use std::fs::{self, OpenOptions};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{Emitter, Manager, RunEvent, WindowEvent};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

struct BackendState(Mutex<Option<Child>>);

fn find_uv_binary() -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        return PathBuf::from("uv");
    }
    #[cfg(not(target_os = "windows"))]
    {
        for candidate in ["/opt/homebrew/bin/uv", "/usr/local/bin/uv"] {
            let p = Path::new(candidate);
            if p.exists() {
                return p.to_path_buf();
            }
        }
        PathBuf::from("uv")
    }
}

fn backend_port_in_use() -> bool {
    let addr: SocketAddr = "127.0.0.1:47321".parse().unwrap();
    TcpStream::connect_timeout(&addr, Duration::from_millis(150)).is_ok()
}

fn open_backend_log() -> Option<(Stdio, Stdio)> {
    #[cfg(target_os = "windows")]
    let log_dir = {
        let base = std::env::var_os("LOCALAPPDATA")
            .or_else(|| std::env::var_os("USERPROFILE").map(|p| PathBuf::from(p).join("AppData/Local").into_os_string()))?;
        PathBuf::from(base).join("FileMind").join("logs")
    };
    #[cfg(not(target_os = "windows"))]
    let log_dir = {
        let home = std::env::var_os("HOME")?;
        PathBuf::from(home).join("Library/Logs/FileMind")
    };

    fs::create_dir_all(&log_dir).ok()?;
    let log_path = log_dir.join("backend.log");
    let stdout_file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
        .ok()?;
    let stderr_file = stdout_file.try_clone().ok()?;
    Some((Stdio::from(stdout_file), Stdio::from(stderr_file)))
}

fn spawn_with_log(cmd: &mut Command) -> Option<Child> {
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    if let Some((out, err)) = open_backend_log() {
        cmd.stdout(out).stderr(err);
    }
    match cmd.spawn() {
        Ok(child) => Some(child),
        Err(err) => {
            eprintln!("Failed to spawn Python backend: {err}");
            None
        }
    }
}

fn show_main_window(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn spawn_backend(app: &tauri::AppHandle) -> Option<Child> {
    if backend_port_in_use() {
        return None;
    }

    // In release builds, prefer the bundled PyInstaller --onedir backend (instant startup, zero temp extraction).
    #[cfg(not(debug_assertions))]
    {
        if let Ok(res_dir) = app.path().resource_dir() {
            #[cfg(target_os = "windows")]
            let candidates = [
                "backend/filemind-backend.exe",
                "resources/backend/filemind-backend.exe",
            ];
            #[cfg(not(target_os = "windows"))]
            let candidates = [
                "backend/filemind-backend",
                "resources/backend/filemind-backend",
            ];
            for rel in candidates {
                let candidate = res_dir.join(rel);
                if candidate.exists() {
                    let mut cmd = Command::new(&candidate);
                    return spawn_with_log(&mut cmd);
                }
            }
        }
    }
    let _ = app;

    let manifest_dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    let backend_dir = manifest_dir.parent()?.join("backend");
    if !backend_dir.exists() {
        eprintln!("Backend directory not found: {:?}", backend_dir);
        return None;
    }

    #[cfg(target_os = "windows")]
    let venv_python = backend_dir.join(".venv").join("Scripts").join("python.exe");
    #[cfg(not(target_os = "windows"))]
    let venv_python = backend_dir.join(".venv/bin/python");

    let mut cmd = if venv_python.exists() {
        let mut c = Command::new(venv_python);
        c.args(["-m", "filemind"]);
        c
    } else {
        let uv_bin = find_uv_binary();
        let mut c = Command::new(uv_bin);
        if let Some(dir_str) = backend_dir.to_str() {
            c.args(["run", "--offline", "--project", dir_str, "python", "-m", "filemind"]);
        } else {
            return None;
        }
        c
    };

    cmd.current_dir(&backend_dir)
        .env("PYTHONPATH", &backend_dir);

    spawn_with_log(&mut cmd)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        show_main_window(app);
                    }
                })
                .build(),
        )
        .manage(BackendState(Mutex::new(None)))
        .setup(|app| {
            let child = spawn_backend(app.handle());
            if let Some(state) = app.try_state::<BackendState>() {
                if let Ok(mut guard) = state.0.lock() {
                    *guard = child;
                }
            }

            // Menu bar / system tray icon
            let open_item =
                MenuItem::with_id(app, "open", "打开 FileMind (Alt+Space)", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "退出 FileMind", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("FileMind - 本地文件检索与预览")
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "open" => show_main_window(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        show_main_window(tray.app_handle());
                    }
                });

            if let Some(icon) = app.default_window_icon().cloned() {
                tray_builder = tray_builder.icon(icon);
            }
            tray_builder.build(app)?;

            let shortcut = Shortcut::new(Some(Modifiers::ALT), Code::Space);
            if let Err(err) = app.global_shortcut().register(shortcut) {
                eprintln!("Warning: could not register Alt+Space shortcut: {err}");
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
                let _ = window.emit("filemind://hidden", ());
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building FileMind application");

    app.run(|app_handle, event| {
        if matches!(event, RunEvent::Exit) {
            if let Some(state) = app_handle.try_state::<BackendState>() {
                if let Ok(mut guard) = state.0.lock() {
                    if let Some(mut child) = guard.take() {
                        let _ = child.kill();
                        let _ = child.wait();
                    }
                }
            }
        }
    });
}
