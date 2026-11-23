//! Python sidecar 进程管理（样板代码，零业务逻辑）。
//!
//! 职责（架构文档 §2.1 三层进程模型）：
//! 1. **启动前端口预检**（固定端口 8756，⛔ 不静默换端口）：
//!    - 端口空闲 → 本进程拉起 sidecar，并在退出时终止它；
//!    - `/api/health/identity` 与当前应用匹配 → 复用，不重复拉起、退出时也不终止；
//!    - 被其它程序占用 → 明确报错并让壳以非零码退出。
//! 2. **Windows 编码红线**：注入 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`。
//! 3. **日志**：stdout / stderr 逐行重定向到 `logging::log_dir()/sidecar.log`。
//! 4. **意外退出 → 退避重启**：上限 [`MAX_RESTARTS`] 次，超限落日志后放弃。
//! 5. **退出钩子**：`taskkill /PID <pid> /T /F` 终止整棵进程树
//!    （`uv run` 会派生 python 子进程，只杀直接子进程会残留 8756 监听）。

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
#[cfg(debug_assertions)]
use std::path::Path;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use crate::logging;
use crate::sidecar_identity::SidecarIdentity;

/// sidecar 绑定地址：仅回环，不对外（架构文档 §2.1）。
pub const BACKEND_HOST: &str = "127.0.0.1";
/// sidecar 固定端口：dev / prod 一致，前端与构建脚本都依赖该常量。
pub const BACKEND_PORT: u16 = 8756;
/// 健康检查期望的服务名（与 backend/app/main.py 的 SERVICE_NAME 一致）。
const SERVICE_NAME: &str = "curtain-backend";
const HEALTH_PATH: &str = "/api/health/identity";

/// sidecar 意外退出后的最大重启次数（超过则放弃并落日志）。
const MAX_RESTARTS: u32 = 3;
/// 拉起后等待健康检查通过的上限。
const READY_TIMEOUT: Duration = Duration::from_secs(45);
/// 监控轮询间隔。
const POLL_INTERVAL: Duration = Duration::from_millis(500);
/// Windows：不给子进程创建控制台窗口（release 外壳无控制台）。
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// dev 模式 sidecar 的启动方式（仓库 `backend/` 内 uv + uvicorn）。
#[cfg(debug_assertions)]
const SPAWN_DESC: &str =
    "dev：backend/ 目录 `uv run uvicorn app.main:app --host 127.0.0.1 --port 8756`";
/// prod 模式 sidecar 的启动方式（Tauri externalBin 携带的 PyInstaller onedir 产物）。
#[cfg(not(debug_assertions))]
const SPAWN_DESC: &str =
    "prod：externalBin `binaries/curtain-backend` 打包产物（与本程序同目录，已去 target-triple 后缀）";

/// `/api/health/identity` 解析结果。
#[derive(Debug, Clone, serde::Deserialize)]
pub struct Health {
    pub status: String,
    pub service: String,
    pub version: String,
    #[serde(flatten)]
    identity: SidecarIdentity,
}

impl Health {
    fn mismatch(&self, expected: &SidecarIdentity) -> Option<&'static str> {
        if self.service != SERVICE_NAME || self.status != "ok" {
            Some("监听方不是已就绪的帷幕后端")
        } else if self.version != env!("CARGO_PKG_VERSION") {
            Some("桌面应用与后端版本不同")
        } else {
            expected.mismatch(&self.identity)
        }
    }
}

/// 8756 端口的四种状态。
#[derive(Debug)]
enum PortState {
    /// 无人监听 → 需要本进程拉起 sidecar。
    Free,
    /// 监听方就是《帷幕》后端 → 复用。
    Reused(Health),
    /// 被其它程序占用（或返回的不是预期 health）→ 致命错误。
    Foreign(String),
    /// 无监听者，但操作系统不允许绑定（如 Windows 动态端口保留）。
    Unavailable(String),
}

/// sidecar 监督者：负责拉起、监控、重启、终止。
///
/// 只有一个后台线程持有 `Child`（见 [`BackendSupervisor::supervise`]），
/// 退出路径通过 pid + `taskkill /T` 终止进程树，避免跨线程共享句柄。
pub struct BackendSupervisor {
    expected: SidecarIdentity,
    /// true = 本进程拉起并负责终止；false = 复用了已存在的外部服务。
    managed: bool,
    shutting_down: AtomicBool,
    /// 当前 sidecar PID。锁覆盖拉起、回收和退出清理，防止只杀父进程后失去进程树。
    pid: Mutex<Option<u32>>,
    /// 最近一次探测到的健康状态摘要（仅用于日志）。
    last_health: Mutex<Option<Health>>,
}

/// 启动前预检 + 拉起 sidecar。
///
/// 返回 `Err` 表示必须让外壳以非零码退出（端口被别的程序占用、backend 目录缺失等）。
pub fn boot() -> Result<Arc<BackendSupervisor>, String> {
    let address = backend_address();
    #[cfg(debug_assertions)]
    let artifact = dev_backend_dir()?;
    #[cfg(not(debug_assertions))]
    let artifact = resolve_sidecar_executable()?;
    let expected = SidecarIdentity::capture(artifact, !cfg!(debug_assertions))?;

    match probe_port(&address, &expected) {
        PortState::Reused(health) => {
            logging::shell(&format!(
                "端口 {BACKEND_PORT} 已有《帷幕》后端在运行（service={} version={} status={}），复用该进程；退出时不终止它",
                health.service, health.version, health.status
            ));
            let supervisor = Arc::new(BackendSupervisor {
                expected,
                managed: false,
                shutting_down: AtomicBool::new(false),
                pid: Mutex::new(None),
                last_health: Mutex::new(Some(health)),
            });
            Ok(supervisor)
        }
        PortState::Foreign(reason) => Err(format!(
            "端口 {BACKEND_PORT} 已被占用（{reason}）。\
请从系统托盘退出另一份帷幕，或关闭占用 {BACKEND_HOST}:{BACKEND_PORT} 的程序后重试。"
        )),
        PortState::Unavailable(reason) => Err(reason),
        PortState::Free => {
            logging::shell(&format!(
                "端口 {BACKEND_PORT} 空闲，本进程拉起 sidecar：{SPAWN_DESC}"
            ));
            let supervisor = Arc::new(BackendSupervisor {
                expected,
                managed: true,
                shutting_down: AtomicBool::new(false),
                pid: Mutex::new(None),
                last_health: Mutex::new(None),
            });
            let worker = Arc::clone(&supervisor);
            thread::Builder::new()
                .name("curtain-sidecar-supervisor".to_string())
                .spawn(move || worker.supervise())
                .map_err(|error| format!("创建 sidecar 监控线程失败：{error}"))?;
            Ok(supervisor)
        }
    }
}

impl BackendSupervisor {
    /// 应用退出钩子：终止 sidecar 进程树（幂等，可重复调用）。
    pub fn shutdown(&self) {
        if !self.managed {
            logging::shell("sidecar 由外部进程提供（复用模式），退出时不终止");
            return;
        }
        if self.shutting_down.swap(true, Ordering::SeqCst) {
            return;
        }

        let owned_pid = self.pid.lock().expect("pid mutex poisoned");
        match *owned_pid {
            Some(pid) => {
                logging::shell(&format!(
                    "终止 sidecar 进程树：taskkill /PID {pid} /T /F（覆盖 uv → python 子进程）"
                ));
                kill_process_tree(pid);
            }
            None => logging::shell("退出时 sidecar 尚未记录 pid（可能仍在拉起或已被复用）"),
        }
    }

    /// 供启动日志使用的一行状态。
    pub fn status_line(&self) -> String {
        let pid = *self.pid.lock().expect("pid mutex poisoned");
        let health = self
            .last_health
            .lock()
            .expect("health mutex poisoned")
            .clone();
        let source = if self.managed {
            "本进程拉起（退出时终止）"
        } else {
            "复用外部已启动服务（退出时不终止）"
        };
        match (pid, health) {
            (Some(pid), Some(health)) => format!(
                "sidecar 状态：pid={pid}｜{source}｜健康 {}/{}/{}",
                health.status, health.service, health.version
            ),
            (Some(pid), None) => format!("sidecar 状态：pid={pid}｜{source}｜健康检查尚未通过"),
            (None, _) => format!("sidecar 状态：尚未拉起｜{source}"),
        }
    }

    /// 后台线程主体：拉起 → 探活 → 监控 → （意外退出则退避重启）。
    fn supervise(&self) {
        let mut attempt: u32 = 0;

        loop {
            let spawn = {
                let mut owned_pid = self.pid.lock().expect("pid mutex poisoned");
                if self.shutting_down.load(Ordering::SeqCst) {
                    return;
                }
                spawn_sidecar(&self.expected).map(|child| {
                    *owned_pid = Some(child.id());
                    child
                })
            };
            let mut child = match spawn {
                Ok(child) => child,
                Err(error) => {
                    logging::shell(&format!("sidecar 拉起失败：{error}"));
                    attempt += 1;
                    if attempt > MAX_RESTARTS {
                        logging::shell(&format!(
                            "sidecar 连续拉起失败 {MAX_RESTARTS} 次，放弃自动重启；请按日志排障后重启应用"
                        ));
                        return;
                    }
                    if self.wait(Duration::from_secs(1 << attempt.min(3))) {
                        return;
                    }
                    continue;
                }
            };

            let pid = child.id();
            logging::shell(&format!(
                "sidecar 已拉起：pid={pid}｜{SPAWN_DESC}｜环境 PYTHONUTF8=1 PYTHONIOENCODING=utf-8"
            ));

            pipe_output(&mut child);
            if self.wait_until_healthy() {
                // 复盘 S3：健康拉起 = 重启预算重置——服务确认可用后把 attempt 归零，
                // 长跑数月的单次意外退出不该被历史累计失败次数拖累到提前放弃重启；
                // 未通过健康检查的退出（拉起即崩）仍按既有计数退避，⛔ 不无限重启。
                attempt = 0;
            }

            let exit = loop {
                {
                    let mut owned_pid = self.pid.lock().expect("pid mutex poisoned");
                    // 由退出钩子终止整棵树。此处单杀启动器会让 taskkill 找不到子进程。
                    if self.shutting_down.load(Ordering::SeqCst) {
                        return;
                    }
                    match child.try_wait() {
                        Ok(Some(status)) => {
                            *owned_pid = None;
                            break Some(status.to_string());
                        }
                        Ok(None) => {}
                        Err(error) => {
                            logging::shell(&format!("监控 sidecar 进程失败：{error}"));
                            kill_process_tree(pid);
                            *owned_pid = None;
                            break None;
                        }
                    }
                }
                thread::sleep(POLL_INTERVAL);
            };

            *self.last_health.lock().expect("health mutex poisoned") = None;
            if self.shutting_down.load(Ordering::SeqCst) {
                return;
            }

            match exit {
                Some(status) => logging::shell(&format!("sidecar 意外退出：{status}")),
                None => logging::shell("sidecar 意外退出：无法读取退出状态"),
            }

            attempt += 1;
            if attempt > MAX_RESTARTS {
                logging::shell(&format!(
                    "sidecar 重启次数已达上限（{MAX_RESTARTS} 次），停止自动重启；请查看日志排障"
                ));
                return;
            }

            let backoff = Duration::from_millis(1_000 * (1u64 << (attempt - 1)));
            logging::shell(&format!(
                "第 {attempt}/{MAX_RESTARTS} 次退避重启，等待 {} ms",
                backoff.as_millis()
            ));
            if self.wait(backoff) {
                return;
            }
        }
    }

    /// 阻塞等待指定时长；返回 true 表示期间收到了退出请求。
    fn wait(&self, duration: Duration) -> bool {
        let deadline = Instant::now() + duration;
        while Instant::now() < deadline {
            if self.shutting_down.load(Ordering::SeqCst) {
                return true;
            }
            thread::sleep(Duration::from_millis(100).min(duration));
        }
        self.shutting_down.load(Ordering::SeqCst)
    }

    /// 有界轮询健康检查，通过后记录一行日志并返回 true；超时只告警（不杀进程，
    /// 交由监控循环判定）并返回 false——返回值供复盘 S3 的重启预算复位判定。
    fn wait_until_healthy(&self) -> bool {
        let address = backend_address();
        let deadline = Instant::now() + READY_TIMEOUT;

        while Instant::now() < deadline {
            if self.shutting_down.load(Ordering::SeqCst) {
                return false;
            }
            if let Some(health) = fetch_health(&address) {
                if health.mismatch(&self.expected).is_none() {
                    logging::shell(&format!(
                        "sidecar 健康检查通过：HTTP 200 {HEALTH_PATH} → status={} service={} version={}",
                        health.status, health.service, health.version
                    ));
                    *self.last_health.lock().expect("health mutex poisoned") = Some(health);
                    return true;
                }
            }
            thread::sleep(POLL_INTERVAL);
        }

        logging::shell(&format!(
            "sidecar 启动后 {}s 内未通过健康检查（继续监控，日志见 sidecar.log）",
            READY_TIMEOUT.as_secs()
        ));
        false
    }
}

/// 拉起 sidecar。
///
/// dev：在仓库 `backend/` 目录执行 `uv run uvicorn app.main:app --host 127.0.0.1 --port 8756`，
/// 路径以 `CARGO_MANIFEST_DIR`（= `<repo>/src-tauri`）相对解析，不硬编码绝对路径。
#[cfg(debug_assertions)]
fn spawn_sidecar(expected: &SidecarIdentity) -> Result<Child, String> {
    let backend_dir = &expected.artifact;
    let mut command = Command::new("uv");
    command
        .args([
            "run",
            "uvicorn",
            "app.main:app",
            "--host",
            BACKEND_HOST,
            "--port",
            &BACKEND_PORT.to_string(),
        ])
        .current_dir(backend_dir);
    configure_child(&mut command, expected);
    command.spawn().map_err(|error| {
        format!(
            "在 {} 执行 uv run uvicorn 失败：{error}",
            backend_dir.display()
        )
    })
}

/// 拉起 sidecar（prod）。
///
/// `tauri.conf.json` 的 `bundle.externalBin: ["binaries/curtain-backend"]` 约定：
/// 构建脚本把 PyInstaller onedir 产物按 target-triple 命名放进 `src-tauri/binaries/`
/// （Windows：`binaries/curtain-backend-x86_64-pc-windows-msvc.exe`），
/// Tauri 打包时复制到主程序同目录并去掉 target-triple 后缀（`curtain-backend.exe`）。
#[cfg(not(debug_assertions))]
fn spawn_sidecar(expected: &SidecarIdentity) -> Result<Child, String> {
    let executable = &expected.artifact;
    let mut command = Command::new(executable);
    configure_child(&mut command, expected);
    command
        .spawn()
        .map_err(|error| format!("启动 sidecar {} 失败：{error}", executable.display()))
}

/// dev 模式 backend 目录（`<repo>/backend`）。
#[cfg(debug_assertions)]
fn dev_backend_dir() -> Result<PathBuf, String> {
    let repo_root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .ok_or_else(|| "无法从 CARGO_MANIFEST_DIR 推导仓库根目录".to_string())?;
    let backend_dir = repo_root.join("backend");
    if !backend_dir.is_dir() {
        return Err(format!(
            "dev 模式需要仓库 backend/ 目录（期望 {}），未找到；先执行 `cd backend && uv sync`",
            backend_dir.display()
        ));
    }
    Ok(backend_dir)
}

/// prod 模式 sidecar 可执行文件（与主程序同目录）。
#[cfg(not(debug_assertions))]
fn resolve_sidecar_executable() -> Result<PathBuf, String> {
    let exe_dir = std::env::current_exe()
        .map_err(|error| format!("获取当前程序路径失败：{error}"))?
        .parent()
        .ok_or_else(|| "当前程序没有父目录".to_string())?
        .to_path_buf();

    let name = format!("curtain-backend{}", std::env::consts::EXE_SUFFIX);
    let candidates = [exe_dir.join(&name), exe_dir.join("binaries").join(&name)];
    candidates
        .iter()
        .find(|path| path.is_file())
        .cloned()
        .ok_or_else(|| {
            format!(
                "未找到 sidecar 可执行文件 {name}（查找位置：{}、{}）；请先运行 scripts/build.ps1 生成 externalBin 产物",
                candidates[0].display(),
                candidates[1].display()
            )
        })
}

/// 统一的子进程配置：编码红线环境变量 + 管道输出 + 不弹控制台窗口。
fn configure_child(command: &mut Command, expected: &SidecarIdentity) {
    command
        // Windows 编码红线：强制 Python 以 UTF-8 处理 stdio 与源码（架构文档 §5）。
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        // 日志实时性：不让 Python 侧 stdout/stderr 缓冲住 uvicorn 的启动日志。
        .env("PYTHONUNBUFFERED", "1")
        .env("CURTAIN_DATA_DIR", &expected.data_dir)
        .env("CURTAIN_RESOURCES_DIR", &expected.resources_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
}

/// 把 sidecar 的 stdout / stderr 逐行重定向进日志文件。
fn pipe_output(child: &mut Child) {
    if let Some(stdout) = child.stdout.take() {
        spawn_reader(stdout, "out");
    }
    if let Some(stderr) = child.stderr.take() {
        spawn_reader(stderr, "err");
    }
}

fn spawn_reader<R>(reader: R, tag: &'static str)
where
    R: Read + Send + 'static,
{
    let _ = thread::Builder::new()
        .name(format!("curtain-sidecar-{tag}"))
        .spawn(move || {
            let mut buffer = Vec::new();
            let mut reader = BufReader::new(reader);
            loop {
                buffer.clear();
                match reader.read_until(b'\n', &mut buffer) {
                    Ok(0) => break,
                    Ok(_) => {
                        // 按 UTF-8 lossy 解码：即使 sidecar 输出混入非 UTF-8 字节也不会丢掉整行日志。
                        let line = String::from_utf8_lossy(&buffer);
                        logging::sidecar_line(tag, line.trim_end_matches(['\r', '\n']));
                    }
                    Err(error) => {
                        logging::sidecar_line(tag, &format!("<读取失败：{error}>"));
                        break;
                    }
                }
            }
        });
}

/// `taskkill /PID <pid> /T /F`：连整棵进程树一起终止。
fn kill_process_tree(pid: u32) {
    let mut command = Command::new("taskkill");
    command
        .args(["/PID", &pid.to_string(), "/T", "/F"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    match command.status() {
        Ok(status) => logging::shell(&format!("taskkill 退出码：{status}")),
        Err(error) => logging::shell(&format!(
            "taskkill 执行失败：{error}（sidecar pid={pid} 可能残留）"
        )),
    }
}

fn backend_address() -> SocketAddr {
    SocketAddr::from(([127, 0, 0, 1], BACKEND_PORT))
}

/// 连接失败不代表能绑定：还必须实际 bind，避免把 Windows 保留端口判为空闲。
fn probe_port(address: &SocketAddr, expected: &SidecarIdentity) -> PortState {
    match fetch_health(address) {
        Some(health) => match health.mismatch(expected) {
            Some(reason) => PortState::Foreign(reason.to_string()),
            None => PortState::Reused(health),
        },
        None => match TcpStream::connect_timeout(address, Duration::from_millis(500)) {
            Ok(_) => {
                PortState::Foreign("监听方无法确认后端身份，可能是旧版帷幕或其它程序".to_string())
            }
            Err(_) => match TcpListener::bind(address) {
                // 探针在返回前关闭；不持有监听句柄，也不接收业务连接。
                Ok(listener) => {
                    drop(listener);
                    PortState::Free
                }
                Err(error) => PortState::Unavailable(bind_failure_message(address, &error)),
            },
        },
    }
}

fn bind_failure_message(address: &SocketAddr, error: &std::io::Error) -> String {
    if error.kind() == std::io::ErrorKind::PermissionDenied {
        format!(
            "后端地址 {address} 无法绑定（{error}）。Windows 可能为 WinNAT/Hyper-V/WSL 保留了此端口。\
请先运行 `netsh interface ipv4 show excludedportrange protocol=tcp` 检查；\
开发环境可运行 `pwsh -File scripts/repair-backend-port.ps1` 诊断，\
需要修复时在管理员 PowerShell 显式使用 `-Apply`。不自动改端口、重启网络服务或提升权限。"
        )
    } else {
        format!("后端地址 {address} 无法绑定（{error}）；请排查端口占用及系统网络状态后重试。")
    }
}

/// 用标准库手写一次最小 HTTP GET，避免为一个探针引入 HTTP 客户端依赖。
fn fetch_health(address: &SocketAddr) -> Option<Health> {
    let mut stream = TcpStream::connect_timeout(address, Duration::from_millis(800)).ok()?;
    let timeout = Some(Duration::from_millis(1_500));
    stream.set_read_timeout(timeout).ok()?;
    stream.set_write_timeout(timeout).ok()?;

    let request = format!(
        "GET {HEALTH_PATH} HTTP/1.1\r\nHost: {BACKEND_HOST}:{BACKEND_PORT}\r\nAccept: application/json\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(request.as_bytes()).ok()?;

    let mut raw = Vec::new();
    stream.take(64 * 1024).read_to_end(&mut raw).ok()?;
    let text = String::from_utf8_lossy(&raw);

    let (head, body) = text.split_once("\r\n\r\n")?;
    if !head.starts_with("HTTP/1.1 200") && !head.starts_with("HTTP/1.0 200") {
        return None;
    }

    serde_json::from_str(body.trim()).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_identity() -> SidecarIdentity {
        SidecarIdentity {
            mode: "dev".into(),
            artifact: PathBuf::from("backend"),
            build: "build-a".into(),
            data_dir: PathBuf::from("data-a"),
            resources_dir: PathBuf::from("resources-a"),
        }
    }

    /// 走真实 HTTP socket，拒绝健康但版本、模式、构建或目录身份不同的实例。
    fn serve_health(
        status: &str,
        service: &str,
        version: &str,
        identity: &SidecarIdentity,
    ) -> (SocketAddr, thread::JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let body = serde_json::json!({
            "status":status,"service":service,"version":version,"mode":identity.mode,
            "artifact":identity.artifact,"build":identity.build,"data_dir":identity.data_dir,
            "resources_dir":identity.resources_dir,
        })
        .to_string();
        let worker = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            stream
                .set_read_timeout(Some(Duration::from_secs(3)))
                .unwrap();
            let mut request = [0; 2048];
            let _ = stream.read(&mut request).unwrap();
            write!(
                stream,
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                body.len(),
                body
            )
            .unwrap();
        });
        (address, worker)
    }

    #[test]
    fn reuses_only_healthy_curtain_backend() {
        let expected = test_identity();
        let version = env!("CARGO_PKG_VERSION");
        for (status, service, actual_version, reused) in [
            ("ok", SERVICE_NAME, version, true),
            ("starting", SERVICE_NAME, version, false),
            ("ok", "another-service", version, false),
            ("ok", SERVICE_NAME, "older", false),
        ] {
            let (address, worker) = serve_health(status, service, actual_version, &expected);
            let state = probe_port(&address, &expected);
            assert_eq!(matches!(state, PortState::Reused(_)), reused, "{state:?}");
            if !reused {
                assert!(matches!(state, PortState::Foreign(_)), "{state:?}");
            }
            worker.join().unwrap();
        }
    }

    #[test]
    fn rejects_healthy_backend_with_different_identity() {
        let expected = test_identity();
        for identity in [
            SidecarIdentity {
                mode: "prod".into(),
                ..expected.clone()
            },
            SidecarIdentity {
                artifact: PathBuf::from("other-backend"),
                ..expected.clone()
            },
            SidecarIdentity {
                build: "build-b".into(),
                ..expected.clone()
            },
            SidecarIdentity {
                data_dir: PathBuf::from("data-b"),
                ..expected.clone()
            },
            SidecarIdentity {
                resources_dir: PathBuf::from("resources-b"),
                ..expected.clone()
            },
        ] {
            let (address, worker) =
                serve_health("ok", SERVICE_NAME, env!("CARGO_PKG_VERSION"), &identity);
            assert!(matches!(
                probe_port(&address, &expected),
                PortState::Foreign(_)
            ));
            worker.join().unwrap();
        }
    }

    #[test]
    fn free_port_probe_releases_its_listener() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        drop(listener);
        assert!(matches!(
            probe_port(&address, &test_identity()),
            PortState::Free
        ));
        // 探针不得占着端口，否则真实 sidecar 会随即绑定失败。
        let _listener = TcpListener::bind(address).unwrap();
    }

    #[test]
    fn rejects_non_http_listener() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let worker = thread::spawn(move || {
            for _ in 0..2 {
                let (stream, _) = listener.accept().unwrap();
                drop(stream);
            }
        });
        assert!(matches!(
            probe_port(&address, &test_identity()),
            PortState::Foreign(_)
        ));
        worker.join().unwrap();
    }

    #[test]
    fn denied_bind_reports_reservation_and_explicit_repair() {
        let message = bind_failure_message(
            &backend_address(),
            &std::io::Error::from(std::io::ErrorKind::PermissionDenied),
        );
        assert!(message.contains("8756"));
        assert!(message.contains("excludedportrange"));
        assert!(message.contains("repair-backend-port.ps1"));
        assert!(message.contains("-Apply"));
    }

    #[test]
    fn other_bind_failures_do_not_claim_windows_reservation() {
        let message = bind_failure_message(
            &backend_address(),
            &std::io::Error::from(std::io::ErrorKind::AddrInUse),
        );
        assert!(message.contains("无法绑定"));
        assert!(!message.contains("WinNAT"));
    }
}
