#requires -Version 7.0
<#
.SYNOPSIS
    《帷幕》一键构建脚本（**初版骨架**，完整版 Day 10 R1 收口）。

.DESCRIPTION
    链路（对齐架构文档 §五 构建与分发）：
      1. uv sync                                   —— 同步后端依赖
      2. PyInstaller onedir 打包 sidecar            —— backend/curtain-backend.spec（⛔ 禁 onefile）
      3. 产物按 Windows target-triple 命名复制       —— src-tauri/binaries/curtain-backend-<triple>.exe
      4. pnpm build                                —— 前端静态产物 → frontend/dist
      5. tauri build（叠加 prod 配置）              —— 内嵌前端资产 + sidecar → MSI / NSIS

    本轮（R2）只保证脚本骨架可运行：用 -DryRun 打印计划即可自检，不实际执行耗时步骤。

.PARAMETER DryRun
    只打印将要执行的命令与路径，不执行任何构建（用于 CI/自检）。

.PARAMETER TargetTriple
    sidecar 产物的 target-triple 后缀；Windows 默认 x86_64-pc-windows-msvc（Tauri externalBin 命名要求）。

.PARAMETER SkipFrontendBuild
    跳过 `pnpm build`（前端产物已最新时使用）。

.PARAMETER SkipTauriBuild
    跳过 `tauri build`（只出 sidecar 产物 + 前端产物时使用）。

.EXAMPLE
    pwsh -File scripts/build.ps1 -DryRun
    pwsh -File scripts/build.ps1
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$TargetTriple = 'x86_64-pc-windows-msvc',
    [switch]$SkipFrontendBuild,
    [switch]$SkipTauriBuild
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $repoRoot 'backend'
$frontendDir = Join-Path $repoRoot 'frontend'
$tauriDir = Join-Path $repoRoot 'src-tauri'
$binariesDir = Join-Path $tauriDir 'binaries'

# PyInstaller onedir 产物 → Tauri externalBin 命名（去后缀由 Tauri 打包时完成）
$sidecarSource = Join-Path $backendDir 'dist\curtain-backend\curtain-backend.exe'
$sidecarTarget = Join-Path $binariesDir "curtain-backend-$TargetTriple.exe"

function Invoke-Step {
    param(
        [Parameter(Mandatory = $true)][string]$Title,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][string]$Command,
        [Parameter(Mandatory = $true)][scriptblock]$Action
    )

    Write-Host "==> $Title" -ForegroundColor Cyan
    Write-Host "    cwd: $WorkingDirectory"
    Write-Host "    cmd: $Command"
    if ($DryRun) {
        Write-Host '    (DryRun：跳过执行)' -ForegroundColor DarkGray
        return
    }

    Push-Location -LiteralPath $WorkingDirectory
    try {
        & $Action
        if ($LASTEXITCODE -ne 0 -and $null -ne $LASTEXITCODE) {
            throw "步骤失败（退出码 $LASTEXITCODE）：$Title"
        }
    }
    finally {
        Pop-Location
    }
}

Write-Host "《帷幕》构建（sidecar target-triple = $TargetTriple）" -ForegroundColor Green
if ($DryRun) { Write-Host '模式：DryRun（只打印计划）' -ForegroundColor Yellow }

# 1) 后端依赖同步（uv + 清华镜像，工程级配置见 backend/pyproject.toml）
Invoke-Step -Title '后端依赖同步（uv sync）' -WorkingDirectory $backendDir -Command 'uv sync' -Action {
    uv sync
}

# 2) sidecar 打包（onedir；PyInstaller 仅构建期工具，不进项目依赖树——见下方说明）
#    PyInstaller 许可为 GPL-2.0-with-exception：不并入产物依赖清单，因此用 `uv run --with` 临时拉起。
Invoke-Step -Title 'sidecar 打包（PyInstaller onedir）' -WorkingDirectory $backendDir `
    -Command 'uv run --with pyinstaller pyinstaller --noconfirm --clean curtain-backend.spec' `
    -Action {
    uv run --with pyinstaller pyinstaller --noconfirm --clean curtain-backend.spec
}

# 3) 产物复制进 src-tauri/binaries/，按 target-triple 命名（Tauri externalBin 约定）
Write-Host '==> 复制 sidecar 产物到 src-tauri/binaries/' -ForegroundColor Cyan
Write-Host "    from: $sidecarSource"
Write-Host "    to:   $sidecarTarget"
if ($DryRun) {
    Write-Host '    (DryRun：跳过复制)' -ForegroundColor DarkGray
}
else {
    if (-not (Test-Path -LiteralPath $sidecarSource)) {
        throw "未找到 PyInstaller 产物：$sidecarSource（先确认上一步成功）"
    }
    New-Item -ItemType Directory -Force -Path $binariesDir | Out-Null
    Copy-Item -LiteralPath $sidecarSource -Destination $sidecarTarget -Force
}

# 4) 前端构建（Vite 产物 → frontend/dist，作为 Tauri frontendDist）
if ($SkipFrontendBuild) {
    Write-Host '==> 跳过前端构建（-SkipFrontendBuild）' -ForegroundColor DarkGray
}
else {
    Invoke-Step -Title '前端构建（pnpm build）' -WorkingDirectory $repoRoot -Command 'pnpm --dir frontend build' -Action {
        pnpm.cmd --dir frontend build
    }
}

# 5) Tauri 打包：叠加 prod 配置（externalBin 声明在 tauri.prod.conf.json，见 src-tauri/README.md）
if ($SkipTauriBuild) {
    Write-Host '==> 跳过 Tauri 打包（-SkipTauriBuild）' -ForegroundColor DarkGray
}
else {
    Invoke-Step -Title 'Tauri 打包（tauri build，叠加 prod 配置）' -WorkingDirectory $repoRoot `
        -Command 'frontend\node_modules\.bin\tauri.cmd build --config src-tauri/tauri.prod.conf.json（仓库根运行，monorepo 目录发现限制）' `
        -Action {
        & (Join-Path $repoRoot 'frontend\node_modules\.bin\tauri.cmd') build --config src-tauri/tauri.prod.conf.json
    }
}

Write-Host '构建流程结束。' -ForegroundColor Green
