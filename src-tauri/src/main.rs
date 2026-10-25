//! 《帷幕》桌面壳入口（Tauri 2）。
//!
//! 红线（架构文档 §一 红线 #1）：Rust 侧只允许样板代码——
//! **进程管理**（Python sidecar 的拉起 / 探活 / 重启 / 终止）、**窗口管理**、**生命周期**。
//! 任何业务逻辑一律落在 Python sidecar（FastAPI @ 127.0.0.1:8756）或前端 TS。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod logging;
mod sidecar;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use tauri::{RunEvent, WindowEvent};

/// 「主窗口就绪」只记一次日志的标志。
static WINDOW_READY_LOGGED: AtomicBool = AtomicBool::new(false);

fn main() {
    if let Err(error) = logging::init() {
        eprintln!("[curtain-shell] 日志初始化失败：{error}");
    }

    logging::shell("==== 帷幕桌面壳启动 ====");
    logging::shell(&format!(
        "构建模式 {}｜sidecar 固定端口 {}:{}（端口被占用不静默切换）",
        if cfg!(debug_assertions) { "dev" } else { "prod" },
        sidecar::BACKEND_HOST,
        sidecar::BACKEND_PORT
    ));

    // 端口预检 + sidecar 拉起：任何致命情况都在开窗之前明确报错并退出。
    let supervisor = match sidecar::boot() {
        Ok(supervisor) => supervisor,
        Err(error) => {
            logging::shell(&format!("致命错误：{error}"));
            eprintln!("[curtain-shell] 致命错误：{error}");
            std::process::exit(2);
        }
    };

    let supervisor_for_setup = Arc::clone(&supervisor);
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .setup(move |_app| {
            logging::shell("主窗口与 webview 已创建（Tauri setup 完成）");
            logging::shell(&supervisor_for_setup.status_line());
            Ok(())
        })
        .build(tauri::generate_context!())
        .unwrap_or_else(|error| {
            logging::shell(&format!("Tauri 应用构建失败：{error}"));
            std::process::exit(3);
        });

    let supervisor_for_exit = Arc::clone(&supervisor);
    app.run(move |_app_handle, event| match event {
        RunEvent::Ready => logging::shell("Tauri 事件循环就绪（RunEvent::Ready）"),
        RunEvent::WindowEvent {
            ref label,
            event: WindowEvent::Focused(true),
            ..
        } => {
            if !WINDOW_READY_LOGGED.swap(true, Ordering::SeqCst) {
                logging::shell(&format!("主窗口 [{label}] 获得焦点：webview 就绪并已渲染"));
            }
        }
        RunEvent::ExitRequested { .. } => {
            logging::shell("收到退出请求（RunEvent::ExitRequested）");
        }
        // 退出钩子：最后窗口关闭（含用户点 X、任务栏关闭、退出菜单）都会走到这里，
        // 保证 sidecar 进程树不残留（见 sidecar::BackendSupervisor::shutdown）。
        RunEvent::Exit => {
            logging::shell("应用退出（RunEvent::Exit）：终止 sidecar 进程树");
            supervisor_for_exit.shutdown();
        }
        _ => {}
    });

    // 兜底：事件循环正常返回后再次调用（shutdown 幂等）。
    supervisor.shutdown();
    logging::shell("==== 帷幕桌面壳退出 ====");
}
