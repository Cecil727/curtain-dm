# 《帷幕》dev 一键启动脚本
#
# ⚠️ 必须从仓库根运行 tauri CLI：monorepo 布局下 src-tauri/ 与 frontend/ 平级，
#    Tauri CLI 只从当前目录的「子目录」扫描 tauri.conf.json——在 frontend/ 里跑
#    `pnpm tauri dev` 会 panic（Couldn't recognize the current folder as a Tauri project），
#    `--config` 参数也无法绕过该目录发现逻辑（L1 验收实测，2026-09-14）。
#
# 用法：pwsh -File scripts/dev.ps1
# 效果：tauri dev = 拉起 Vite(5173) + cargo run 桌面壳 + Rust 自动 spawn Python sidecar(8756)

$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

$tauriCli = Join-Path $repoRoot "frontend\node_modules\.bin\tauri.cmd"
if (-not (Test-Path $tauriCli)) {
    Write-Error "未找到 tauri CLI：先在 frontend/ 执行 pnpm install"
    exit 1
}

& $tauriCli dev
exit $LASTEXITCODE
