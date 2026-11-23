use std::sync::Mutex;

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, EventTarget, Manager, State, Window, WindowEvent};

use crate::logging;

const MAIN: &str = "main";
const TRAY_ID: &str = "curtain";
const CREATE: &str = "create-profile";
const PROFILE_PREFIX: &str = "profile:";
const EXIT: &str = "exit";
const PROFILE_ACTION: &str = "curtain://tray-profile";
const EXIT_REQUESTED: &str = "curtain://exit-requested";

/// None 表示主窗口尚未注册退出监听器，关窗默认留在托盘。
#[derive(Default)]
pub(crate) struct CloseBehavior(Mutex<Option<bool>>);

fn tray_menu(app: &AppHandle, names: &[String]) -> tauri::Result<Menu<tauri::Wry>> {
    let create = MenuItem::with_id(app, CREATE, "创建模组档案", true, None::<&str>)?;
    let recent = Submenu::new(app, "最近的模组档案", !names.is_empty())?;
    for name in names.iter().take(5) {
        let item = MenuItem::with_id(
            app,
            format!("{PROFILE_PREFIX}{name}"),
            name.replace('&', "&&"),
            true,
            None::<&str>,
        )?;
        recent.append(&item)?;
    }
    let exit = MenuItem::with_id(app, EXIT, "退出程序", true, None::<&str>)?;
    Menu::with_items(
        app,
        &[
            &create,
            &PredefinedMenuItem::separator(app)?,
            &recent,
            &PredefinedMenuItem::separator(app)?,
            &exit,
        ],
    )
}

fn restore_main(app: &AppHandle) -> tauri::Result<()> {
    if let Some(window) = app.get_webview_window(MAIN) {
        window.show()?;
        window.unminimize()?;
        window.set_focus()?;
    }
    Ok(())
}

fn request_exit(app: &AppHandle) {
    let ready = app.state::<CloseBehavior>().0.lock().unwrap().is_some();
    if ready && app.get_webview_window(MAIN).is_some() {
        let _ = restore_main(app);
        if app
            .emit_to(EventTarget::window(MAIN), EXIT_REQUESTED, ())
            .is_ok()
        {
            return;
        }
    }
    app.exit(0);
}

pub(crate) fn setup(app: &AppHandle) -> tauri::Result<()> {
    let menu = tray_menu(app, &[])?;
    let icon = app
        .default_window_icon()
        .ok_or_else(|| tauri::Error::AssetNotFound("默认窗口图标".into()))?;
    TrayIconBuilder::with_id(TRAY_ID)
        .icon(icon.clone())
        .tooltip("帷幕 Curtain")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                if let Err(error) = restore_main(tray.app_handle()) {
                    logging::shell(&format!("恢复主窗口失败：{error}"));
                }
            }
        })
        .on_menu_event(|app, event| {
            let id = event.id().as_ref();
            if id == EXIT {
                request_exit(app);
                return;
            }
            let profile = id.strip_prefix(PROFILE_PREFIX);
            if id == CREATE || profile.is_some() {
                let _ = restore_main(app);
                if let Err(error) = app.emit_to(EventTarget::window(MAIN), PROFILE_ACTION, profile)
                {
                    logging::shell(&format!("发送托盘档案操作失败：{error}"));
                }
            }
        })
        .build(app)?;
    Ok(())
}

pub(crate) fn on_window_event(window: &Window, event: &WindowEvent) {
    let WindowEvent::CloseRequested { api, .. } = event else {
        return;
    };
    if window.label() != MAIN {
        return;
    }
    api.prevent_close();
    let app = window.app_handle();
    let close_to_tray = app
        .state::<CloseBehavior>()
        .0
        .lock()
        .unwrap()
        .unwrap_or(true);
    if close_to_tray && app.tray_by_id(TRAY_ID).is_some() {
        if let Err(error) = window.hide() {
            logging::shell(&format!("隐藏主窗口失败：{error}"));
        }
    } else {
        request_exit(app);
    }
}

fn require_main(window: &Window) -> Result<(), String> {
    if window.label() == MAIN {
        Ok(())
    } else {
        Err("此操作只对主窗口开放".into())
    }
}

#[tauri::command]
pub(crate) fn set_close_to_tray(
    window: Window,
    behavior: State<'_, CloseBehavior>,
    enabled: bool,
) -> Result<(), String> {
    require_main(&window)?;
    *behavior.0.lock().unwrap() = Some(enabled);
    Ok(())
}

#[tauri::command]
pub(crate) fn set_tray_profiles(window: Window, names: Vec<String>) -> Result<(), String> {
    require_main(&window)?;
    let app = window.app_handle();
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        let menu = tray_menu(app, &names).map_err(|error| error.to_string())?;
        tray.set_menu(Some(menu))
            .map_err(|error| error.to_string())?;
    }
    Ok(())
}

#[tauri::command]
pub(crate) fn exit_app(window: Window) -> Result<(), String> {
    require_main(&window)?;
    window.app_handle().exit(0);
    Ok(())
}
