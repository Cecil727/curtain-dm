//! 极简文件日志（无第三方依赖，UTF-8 无 BOM）。
//!
//! 目录约定：
//! - dev（debug 构建）：`<repo>/.cache/logs/`（`shell.log` = 壳事件，`sidecar.log` = sidecar 输出）
//! - prod（release 构建）：`%LOCALAPPDATA%\Curtain\logs\`
//!
//! 两个文件都是「追加 + 逐行 flush」，保证 sidecar 崩溃时最后一行已经落盘，便于取证。
//! 时间戳统一为 UTC（`...Z`），不引入 chrono / time 依赖。

use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};

static SHELL_LOG: OnceLock<Mutex<File>> = OnceLock::new();
static SIDECAR_LOG: OnceLock<Mutex<File>> = OnceLock::new();

/// 日志目录：dev 落仓库 `.cache/logs/`，prod 落用户数据目录。
#[cfg(debug_assertions)]
pub fn log_dir() -> PathBuf {
    match Path::new(env!("CARGO_MANIFEST_DIR")).parent() {
        Some(repo_root) => repo_root.join(".cache").join("logs"),
        None => PathBuf::from(".cache").join("logs"),
    }
}

#[cfg(not(debug_assertions))]
pub fn log_dir() -> PathBuf {
    let base = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    base.join("Curtain").join("logs")
}

/// 初始化日志文件；失败时以错误字符串返回（调用方决定是否致命）。
pub fn init() -> Result<(), String> {
    let dir = log_dir();
    fs::create_dir_all(&dir)
        .map_err(|error| format!("创建日志目录 {} 失败：{error}", dir.display()))?;

    let shell = open_append(&dir.join("shell.log"))?;
    let sidecar = open_append(&dir.join("sidecar.log"))?;
    let _ = SHELL_LOG.set(Mutex::new(shell));
    let _ = SIDECAR_LOG.set(Mutex::new(sidecar));

    shell_line(&format!("日志目录：{}", dir.display()));
    Ok(())
}

/// 壳自身事件（进程管理 / 窗口 / 生命周期）。
pub fn shell(message: &str) {
    write_line(&SHELL_LOG, "shell", message);
}

/// sidecar 输出的一行；`stream` 取 `"out"`（stdout）或 `"err"`（stderr）。
pub fn sidecar_line(stream: &str, message: &str) {
    write_line(&SIDECAR_LOG, stream, message);
}

fn open_append(path: &Path) -> Result<File, String> {
    OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(|error| format!("打开日志文件 {} 失败：{error}", path.display()))
}

fn write_line(target: &OnceLock<Mutex<File>>, tag: &str, message: &str) {
    let line = format!("{} [{}] {}\n", timestamp_utc(), tag, message);

    if let Some(file) = target.get() {
        if let Ok(mut guard) = file.lock() {
            let _ = guard.write_all(line.as_bytes());
            let _ = guard.flush();
        }
    }

    // 同步到父进程控制台：dev 期 `tauri dev` 终端即可实时看到链路状态。
    print!("{line}");
}

fn shell_line(message: &str) {
    write_line(&SHELL_LOG, "shell", message);
}

fn timestamp_utc() -> String {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    let seconds = now.as_secs() as i64;
    let millis = now.subsec_millis();
    let days = seconds.div_euclid(86_400);
    let second_of_day = seconds.rem_euclid(86_400);
    let (year, month, day) = civil_from_days(days);

    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}.{millis:03}Z",
        second_of_day / 3_600,
        (second_of_day % 3_600) / 60,
        second_of_day % 60
    )
}

/// 公历换算（Howard Hinnant, civil_from_days），避免为时间戳引入依赖。
fn civil_from_days(days_since_epoch: i64) -> (i64, u32, u32) {
    let z = days_since_epoch + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let day_of_era = (z - era * 146_097) as u64;
    let year_of_era =
        (day_of_era - day_of_era / 1_460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let year = year_of_era as i64 + era * 400;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let mp = (5 * day_of_year + 2) / 153;
    let day = (day_of_year - (153 * mp + 2) / 5 + 1) as u32;
    let month = if mp < 10 { mp + 3 } else { mp - 9 } as u32;

    (if month <= 2 { year + 1 } else { year }, month, day)
}
