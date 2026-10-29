#requires -Version 7.0
<#
.SYNOPSIS
诊断固定后端端口 8756；-Apply 显式申请单端口持久保留，避免 WinNAT 动态分配。
.DESCRIPTION
默认只读。-Apply 有更改时需管理员权限；仅在必要时暂停 WinNAT，并在 finally 中恢复。
不删除系统保留范围，不停止 HNS/WSL/Docker，不改防火墙或全局动态端口范围。
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [string]$ResultPath
)

$ErrorActionPreference = 'Stop'
$backendPort = 8756
$netshPath = Join-Path $env:SystemRoot 'System32/netsh.exe'
$report = [ordered]@{
    timestamp = (Get-Date).ToString('o')
    port = $backendPort
    mode = $(if ($Apply) { 'apply' } else { 'diagnose' })
    success = $false
    changed = $false
}

function Get-ExcludedRanges([string]$Store) {
    $lines = @(& $netshPath interface ipv4 show excludedportrange protocol=tcp "store=$Store")
    if ($LASTEXITCODE -ne 0) { throw "查询 $Store 端口保留失败：$($lines -join ' ')" }
    foreach ($line in $lines) {
        # 只解析数字列，不依赖中文/英文标题。星号表示管理员保留。
        if ($line -match '^\s*(\d+)\s+(\d+)\s*(\*)?\s*$') {
            [pscustomobject]@{ start = [int]$Matches[1]; end = [int]$Matches[2]; administered = ($Matches[3] -eq '*') }
        }
    }
}

function Get-PortBindState {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $backendPort)
    $listener.Server.ExclusiveAddressUse = $true
    try {
        $listener.Start()
        return [pscustomobject]@{ state = 'bindable'; code = 0 }
    } catch [System.Net.Sockets.SocketException] {
        return [pscustomobject]@{ state = $_.Exception.SocketErrorCode.ToString(); code = $_.Exception.NativeErrorCode }
    } finally {
        $listener.Stop()
    }
}

function Get-PersistentReservation {
    # 某些 Windows 版本的 netsh store=persistent 列表为空；用官方查询 API 确认持久规则。
    # 不输出或保存内部 reservation token，只返回存在性与错误码。
    if (-not ('CurtainPortRecoveryNative' -as [type])) {
        Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
public static class CurtainPortRecoveryNative {
    [DllImport("iphlpapi.dll", ExactSpelling = true)]
    public static extern uint LookupPersistentTcpPortReservation(ushort startPort, ushort numberOfPorts, out ulong token);
}
'@
    }
    [ulong]$reservationToken = 0
    $networkPort = [uint16][System.Net.IPAddress]::HostToNetworkOrder([int16]$backendPort)
    $status = [CurtainPortRecoveryNative]::LookupPersistentTcpPortReservation($networkPort, 1, [ref]$reservationToken)
    if ($status -notin @(0,1168)) { throw "查询持久 TCP 端口保留失败（Windows 错误码 $status）。" }
    return [pscustomobject]@{ exists = ($status -eq 0); code = $status }
}

function Assert-PortUsable {
    $state = Get-PortBindState
    if ($state.state -eq 'bindable') { return }
    if ($state.state -eq 'AddressAlreadyInUse') {
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$backendPort/api/health" -TimeoutSec 3 -NoProxy
            if ($health.status -eq 'ok' -and $health.service -eq 'curtain-backend') { return }
        } catch { }
    }
    throw "127.0.0.1:$backendPort 仍不可用（$($state.state), $($state.code)）；没有停止任何占用进程。"
}

try {
    $report.activeBefore = @(Get-ExcludedRanges 'active')
    $report.persistentBefore = @(Get-ExcludedRanges 'persistent')
    $report.persistentReservationBefore = Get-PersistentReservation
    $report.bindBefore = Get-PortBindState
    $report.dynamicRange = @(& $netshPath interface ipv4 show dynamicportrange protocol=tcp) -join "`n"
    $report.conflicts = @($report.activeBefore | Where-Object { $_.start -le $backendPort -and $_.end -ge $backendPort })
    $report.winnatBefore = (Get-Service -Name winnat).Status.ToString()

    if ($Apply) {
        $alreadyProtected = $report.persistentReservationBefore.exists
        if (-not $alreadyProtected) {
            $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
            if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
                throw '修复需要管理员 PowerShell。请在管理员终端执行：pwsh -File scripts/repair-backend-port.ps1 -Apply'
            }
            # 有外部监听者时不做系统更改，健康的帷幕后端可保留运行。
            if ($report.bindBefore.state -eq 'AddressAlreadyInUse') { Assert-PortUsable }
            $resumeWinNat = $false
            $added = $false
            try {
                if ($report.winnatBefore -eq 'Running') {
                    # 无 -Force：不级联停止依赖服务。只在这一段修复期间暂停。
                    Stop-Service -Name winnat
                    $resumeWinNat = $true
                    (Get-Service -Name winnat).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(20))
                }
                $remaining = @(Get-ExcludedRanges 'active' | Where-Object { $_.start -le $backendPort -and $_.end -ge $backendPort })
                if ($remaining.Count -gt 0) {
                    throw '暂停 WinNAT 后端口仍在其它保留范围内。为保护系统配置，不自动删除该范围。'
                }
                $output = @(& $netshPath interface ipv4 add excludedportrange protocol=tcp "startport=$backendPort" numberofports=1 store=persistent)
                if ($LASTEXITCODE -ne 0) { throw "添加单端口持久保留失败：$($output -join ' ')" }
                $added = $true
                $report.changed = $true
                if (-not (Get-PersistentReservation).exists) { throw '命令返回成功，但未查到持久 TCP 端口保留，撤回本次规则。' }
                Assert-PortUsable
            } catch {
                # 只撤回本次脚本新建的精确单端口规则，不碰任何原有范围。
                if ($added) {
                    $rollbackOutput = @(& $netshPath interface ipv4 delete excludedportrange protocol=tcp "startport=$backendPort" numberofports=1 store=persistent)
                    $report.rollbackSucceeded = ($LASTEXITCODE -eq 0)
                    $report.rollbackOutput = $rollbackOutput -join ' '
                }
                throw
            } finally {
                if ($resumeWinNat) {
                    Start-Service -Name winnat
                    (Get-Service -Name winnat).WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
                }
            }
        }
        Assert-PortUsable
    }
    $report.activeAfter = @(Get-ExcludedRanges 'active')
    $report.persistentAfter = @(Get-ExcludedRanges 'persistent')
    $report.persistentReservationAfter = Get-PersistentReservation
    $report.bindAfter = Get-PortBindState
    $report.winnatAfter = (Get-Service -Name winnat).Status.ToString()
    $report.success = $true
} catch {
    $report.error = $_.Exception.Message
    [Console]::Error.WriteLine($report.error)
} finally {
    $json = $report | ConvertTo-Json -Depth 8
    if ($ResultPath) { [System.IO.File]::WriteAllText([System.IO.Path]::GetFullPath($ResultPath), $json, [System.Text.UTF8Encoding]::new($false)) }
    Write-Output $json
}
if (-not $report.success) { exit 1 }
