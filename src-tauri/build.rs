//! Tauri 构建期脚本（样板代码）。
//!
//! 职责仅两件：解析 `tauri.conf.json` 并把配置注入编译期（`tauri::generate_context!` 依赖它）、
//! 在 Windows 上写入 exe 资源（图标 / manifest）。不含任何业务逻辑。
fn main() {
    tauri_build::build()
}
