# Windows 后端端口诊断与修复

帷幕固定绑定 `127.0.0.1:8756`，开发代理和生产前端使用同一地址，不自动切换端口。

## 2026-10-29 故障

本机 IPv4 TCP 动态端口范围为 `1024–15000`，包含帷幕使用的 `8756`；Windows 为虚拟网络建立了 `8707–8806` 的活动保留。没有进程监听 `8756`，uvicorn 仍因 `WinError 10013` 无法绑定。

旧的壳预检把“连接被拒绝”直接当作端口空闲，导致开窗后才表现为 `/api/health` 502、后端未响应。现在开发启动脚本与 Rust 壳均实际尝试绑定；禁止绑定时直接报出诊断，健康后端仍可复用，其它监听者仍被拒绝。

## 诊断（无需管理员，无系统更改）

从仓库根执行：

```powershell
pwsh -File scripts/repair-backend-port.ps1
```

输出包括实际绑定结果、活动/持久端口保留、动态端口范围与 WinNAT 状态。部分 Windows 版本的 `netsh store=persistent` 列表为空，脚本另外使用官方 `LookupPersistentTcpPortReservation` API 确认持久规则，报告 `persistentReservationAfter.exists`。以实际绑定结果为准；管理员保留范围中的单端口不等于被其它应用占用。

## 修复（管理员，仅显式执行）

确认可短暂中断 WinNAT 虚拟网络后，在管理员 PowerShell 从仓库根执行：

```powershell
pwsh -File scripts/repair-backend-port.ps1 -Apply
pwsh -File scripts/dev.ps1
```

修复脚本为 `8756` 建立单端口持久管理员保留，避免 WinNAT 将它纳入动态保留块。需要时暂停 WinNAT，结束或失败后恢复原运行状态。已有精确持久规则时不重复添加，也不重启 WinNAT；这条无更改路径可在普通终端执行。脚本不删除系统保留块、不停止 HNS/WSL/Docker、不改防火墙或全局动态端口范围。

若暂停 WinNAT 后仍有其它范围覆盖该端口，脚本报错并恢复服务，不强行删除。如果新规则使端口仍无法绑定，则只回滚本次新建的单端口规则。修复后必须在普通用户环境重新启动帷幕，确认后端与 Vite `/api/health` 均返回 `status=ok, service=curtain-backend`。

可用 `-ResultPath <绝对路径.json>` 保存诊断或修复结果。规则为持久配置，但 Windows 升级或其它网络软件仍可能改变系统状态；启动绑定预检会继续检测，无法保证任意环境永不发生冲突。

仅在不再需要此防护、确认规则确由帷幕修复流程添加时，可在管理员终端撤销该精确规则：

```powershell
netsh interface ipv4 delete excludedportrange protocol=tcp startport=8756 numberofports=1 store=persistent
```

参考：[Microsoft Windows 端口绑定与保留说明](https://learn.microsoft.com/en-us/troubleshoot/windows-server/networking/error-10013-wsaeacces-is-returned)、[持久 TCP 端口保留查询 API](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-lookuppersistenttcpportreservation)。前文包含旧版 Windows Server 的特定缺陷；此处诊断结论以本机端口表及实际绑定测试为准。
