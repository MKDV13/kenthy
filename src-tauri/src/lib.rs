pub mod logging;
pub mod project;
pub mod sidecar;

use project::{load_kth_file, save_kth_file, KthProject};
use serde::Serialize;
use serde_json::{json, Value};
use sidecar::{SidecarConfig, SidecarManager};
use std::path::PathBuf;
use std::process::Command;
use std::sync::Arc;
use std::time::Instant;
use tauri::{AppHandle, Emitter, Manager, RunEvent, State, WindowEvent};

pub struct AppState {
    pub sidecar: Arc<SidecarManager>,
    pub data_dir: PathBuf,
    pub logs_dir: PathBuf,
}

#[derive(Debug, Serialize)]
pub struct AppInfo {
    pub name: String,
    pub version: String,
    pub tauri_version: String,
    pub os: String,
    pub arch: String,
    pub data_dir: String,
    pub logs_dir: String,
    pub sidecar_running: bool,
}

#[derive(Debug, Serialize)]
pub struct HealthResponse {
    pub health: Value,
    pub latency_ms: u64,
}

fn is_valid_plugin_slug(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.len() < 2 || bytes.len() > 48 {
        return false;
    }
    if !bytes[0].is_ascii_lowercase() {
        return false;
    }
    bytes
        .iter()
        .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'-' || *b == b'_')
}

fn is_valid_action_name(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.is_empty() || !bytes[0].is_ascii_lowercase() {
        return false;
    }
    bytes
        .iter()
        .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'_')
}

#[tauri::command]
fn get_app_info(state: State<'_, AppState>) -> AppInfo {
    AppInfo {
        name: "Kenthy".to_string(),
        version: env!("CARGO_PKG_VERSION").to_string(),
        tauri_version: tauri::VERSION.to_string(),
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        data_dir: state.data_dir.display().to_string(),
        logs_dir: state.logs_dir.display().to_string(),
        sidecar_running: state.sidecar.is_running(),
    }
}

#[tauri::command]
async fn engine_health(state: State<'_, AppState>) -> Result<HealthResponse, String> {
    let sidecar = Arc::clone(&state.sidecar);
    tauri::async_runtime::spawn_blocking(move || {
        let start = Instant::now();
        let health = sidecar
            .call("system.health", json!({}), sidecar.boot_timeout_ms())
            .map_err(|e| e.to_string())?;
        let latency_ms = start.elapsed().as_millis() as u64;
        logging::log_info("rpc", &format!("system.health ok ({latency_ms} ms)"));
        Ok(HealthResponse {
            health,
            latency_ms,
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn engine_restart(state: State<'_, AppState>) -> Result<HealthResponse, String> {
    let sidecar = Arc::clone(&state.sidecar);
    tauri::async_runtime::spawn_blocking(move || {
        sidecar.restart().map_err(|e| e.to_string())?;
        let start = Instant::now();
        let health = sidecar
            .call("system.health", json!({}), sidecar.boot_timeout_ms())
            .map_err(|e| e.to_string())?;
        let latency_ms = start.elapsed().as_millis() as u64;
        logging::log_info("rpc", &format!("system.health ok ({latency_ms} ms)"));
        Ok(HealthResponse {
            health,
            latency_ms,
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn list_plugins(state: State<'_, AppState>) -> Result<Value, String> {
    let sidecar = Arc::clone(&state.sidecar);
    tauri::async_runtime::spawn_blocking(move || {
        sidecar
            .call("system.list_plugins", json!({}), 10_000)
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn invoke_plugin(
    state: State<'_, AppState>,
    plugin_id: String,
    action: String,
    params: Option<Value>,
    request_id: Option<String>,
    timeout_ms: Option<u64>,
) -> Result<Value, String> {
    if !is_valid_plugin_slug(&plugin_id) {
        return Err(format!("Invalid plugin id '{plugin_id}'"));
    }
    if !is_valid_action_name(&action) {
        return Err(format!("Invalid plugin action '{action}'"));
    }
    let method = format!("plugin.{plugin_id}.{action}");
    let sidecar = Arc::clone(&state.sidecar);
    let payload = params.unwrap_or_else(|| json!({}));
    let timeout = timeout_ms.unwrap_or(60_000);

    tauri::async_runtime::spawn_blocking(move || {
        let res = match request_id {
            Some(id) if !id.is_empty() => sidecar.call_with_id(id, &method, payload, timeout),
            _ => sidecar.call(&method, payload, timeout),
        };
        res.map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn run_demo_progress(
    state: State<'_, AppState>,
    request_id: Option<String>,
    steps: Option<u32>,
    step_delay_ms: Option<u32>,
) -> Result<Value, String> {
    let sidecar = Arc::clone(&state.sidecar);
    let req_id = request_id
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
    let params = json!({
        "steps": steps.unwrap_or(30),
        "step_delay_ms": step_delay_ms.unwrap_or(120),
    });

    logging::log_info(
        "rpc",
        &format!("Starting system.demo_progress request_id={req_id}"),
    );

    tauri::async_runtime::spawn_blocking(move || {
        sidecar
            .call_with_id(req_id, "system.demo_progress", params, 60_000)
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn cancel_request(state: State<'_, AppState>, request_id: String) -> Result<Value, String> {
    let sidecar = Arc::clone(&state.sidecar);
    logging::log_info(
        "rpc",
        &format!("Sending system.cancel for request_id={request_id}"),
    );
    tauri::async_runtime::spawn_blocking(move || {
        sidecar.cancel(&request_id).map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn save_project_file(path: String, project: KthProject) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        save_kth_file(&PathBuf::from(&path), &project).map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn load_project_file(path: String) -> Result<KthProject, String> {
    tauri::async_runtime::spawn_blocking(move || {
        load_kth_file(&PathBuf::from(&path)).map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

fn write_utf8_text_file(path: &std::path::Path, content: &str) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
    }
    std::fs::write(path, content.as_bytes()).map_err(|e| e.to_string())
}

#[tauri::command]
async fn write_text_file(path: String, content: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        write_utf8_text_file(&PathBuf::from(&path), &content)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn open_logs_dir(state: State<'_, AppState>) -> Result<String, String> {
    let dir = &state.logs_dir;
    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;

    #[cfg(target_os = "windows")]
    let mut cmd = {
        let mut c = Command::new("explorer.exe");
        c.arg(dir);
        c
    };

    #[cfg(target_os = "macos")]
    let mut cmd = {
        let mut c = Command::new("open");
        c.arg(dir);
        c
    };

    #[cfg(all(unix, not(target_os = "macos")))]
    let mut cmd = {
        let mut c = Command::new("xdg-open");
        c.arg(dir);
        c
    };

    cmd.spawn().map_err(|e| e.to_string())?;
    Ok(dir.display().to_string())
}

fn shutdown_sidecar(app_handle: &AppHandle) {
    if let Some(state) = app_handle.try_state::<AppState>() {
        state.sidecar.shutdown();
    }
}

#[tauri::command]
async fn confirm_close_window(app: AppHandle) {
    let app_for_shutdown = app.clone();
    let _ = tauri::async_runtime::spawn_blocking(move || {
        shutdown_sidecar(&app_for_shutdown);
    })
    .await;
    app.exit(0);
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(|app| {
            let data_dir = app
                .path()
                .app_data_dir()
                .unwrap_or_else(|_| std::env::temp_dir().join("dev.kenthy.workbench"));
            let logs_dir = logging::init_logging(&data_dir);

            let app_handle = app.handle().clone();
            let config = if cfg!(debug_assertions) {
                SidecarConfig::default_for(data_dir.clone())
            } else {
                let resource_dir = app.path().resource_dir()?;
                SidecarConfig::packaged_for(data_dir.clone(), resource_dir)
            };
            let sidecar = Arc::new(SidecarManager::new(
                config,
                Arc::new(move |event| {
                    let _ = app_handle.emit("kenthy://rpc-progress", event);
                }),
            ));

            if let Err(err) = sidecar.start() {
                logging::log_error(
                    "sidecar",
                    &format!("Initial sidecar start failed (UI will display offline): {err}"),
                );
            }

            app.manage(AppState {
                sidecar,
                data_dir,
                logs_dir,
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main" {
                match event {
                    WindowEvent::CloseRequested { api, .. } => {
                        api.prevent_close();
                        if let Err(err) = window.emit("kenthy://window-close-requested", ()) {
                            logging::log_error(
                                "window",
                                &format!("Failed to notify UI about close request: {err}"),
                            );
                            shutdown_sidecar(window.app_handle());
                            window.app_handle().exit(0);
                        }
                    }
                    WindowEvent::Destroyed => shutdown_sidecar(window.app_handle()),
                    _ => {}
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            get_app_info,
            engine_health,
            engine_restart,
            list_plugins,
            invoke_plugin,
            run_demo_progress,
            cancel_request,
            save_project_file,
            load_project_file,
            write_text_file,
            open_logs_dir,
            confirm_close_window,
        ])
        .build(tauri::generate_context!())
        .expect("error while building Kenthy Tauri application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            shutdown_sidecar(app_handle);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::write_utf8_text_file;
    use tempfile::TempDir;

    #[test]
    fn writes_utf8_text_file_and_creates_parents() {
        let dir = TempDir::new().expect("tempdir");
        let target = dir.path().join("exports").join("iv_summary.csv");
        let content = "V (V),I (µA)\n-1.0,-10.0\n1.0,10.0\n";
        write_utf8_text_file(&target, content).expect("write utf8 csv");
        let loaded = std::fs::read_to_string(&target).expect("read back csv");
        assert_eq!(loaded, content);
    }
}
