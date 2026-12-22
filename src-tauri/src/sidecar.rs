use crate::logging;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::env;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};
use thiserror::Error;
use uuid::Uuid;

#[cfg(windows)]
use std::os::windows::process::CommandExt;
#[cfg(windows)]
use std::os::windows::io::AsRawHandle;

#[cfg(windows)]
use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
#[cfg(windows)]
use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, SetInformationJobObject,
    JobObjectExtendedLimitInformation, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const SHUTDOWN_GRACE_MS: u64 = 10_000;
const DEFAULT_CALL_TIMEOUT_MS: u64 = 15_000;
const SIDECAR_BOOT_TIMEOUT_MS: u64 = 120_000;

#[cfg(windows)]
struct WindowsJob(HANDLE);

#[cfg(windows)]
// The job handle is exclusively owned by the sidecar manager's state mutex.
unsafe impl Send for WindowsJob {}

#[cfg(windows)]
impl WindowsJob {
    fn assign(child: &Child) -> std::io::Result<Self> {
        let handle = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
        if handle.is_null() {
            return Err(std::io::Error::last_os_error());
        }

        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION =
            unsafe { std::mem::zeroed() };
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let configured = unsafe {
            SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                &mut limits as *mut _ as *mut std::ffi::c_void,
                std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )
        };
        if configured == 0 {
            let error = std::io::Error::last_os_error();
            unsafe { CloseHandle(handle) };
            return Err(error);
        }

        let assigned = unsafe { AssignProcessToJobObject(handle, child.as_raw_handle() as HANDLE) };
        if assigned == 0 {
            let error = std::io::Error::last_os_error();
            unsafe { CloseHandle(handle) };
            return Err(error);
        }

        Ok(Self(handle))
    }
}

#[cfg(windows)]
impl Drop for WindowsJob {
    fn drop(&mut self) {
        unsafe { CloseHandle(self.0) };
    }
}

#[derive(Debug, Error)]
pub enum SidecarError {
    #[error("Sidecar is not running")]
    NotRunning,
    #[error("Failed to spawn Python sidecar '{program}': {source}")]
    Spawn {
        program: String,
        #[source]
        source: std::io::Error,
    },
    #[error("Sidecar I/O error: {0}")]
    Io(#[from] std::io::Error),
    #[error("JSON-RPC serialization error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("Malformed JSON-RPC frame: {0}")]
    Protocol(String),
    #[error("JSON-RPC error ({code}): {message}")]
    Rpc {
        code: i64,
        message: String,
        data: Option<Value>,
    },
    #[error("RPC request '{request_id}' timed out after {timeout_ms} ms")]
    Timeout { request_id: String, timeout_ms: u64 },
    #[error("Sidecar closed stdout before completing request '{request_id}'")]
    ChannelClosed { request_id: String },
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RpcErrorPayload {
    pub code: i64,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data: Option<Value>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RpcProgressEvent {
    pub request_id: Value,
    pub percent: f64,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub stage: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RpcRequest {
    pub jsonrpc: &'static str,
    pub id: String,
    pub method: String,
    pub params: Value,
}

#[derive(Debug, Clone, PartialEq)]
pub enum IncomingRpcFrame {
    Response { id: String, result: Value },
    Error { id: Option<String>, error: RpcErrorPayload },
    Progress(RpcProgressEvent),
}

fn value_id_to_string(value: &Value) -> Option<String> {
    match value {
        Value::String(s) if !s.is_empty() => Some(s.clone()),
        Value::Number(n) => Some(n.to_string()),
        _ => None,
    }
}

pub fn parse_incoming_line(line: &str) -> Result<IncomingRpcFrame, SidecarError> {
    let raw: Value = serde_json::from_str(line)?;
    let obj = raw
        .as_object()
        .ok_or_else(|| SidecarError::Protocol("Frame must be a JSON object".into()))?;

    let version = obj.get("jsonrpc").and_then(Value::as_str);
    if version != Some("2.0") {
        return Err(SidecarError::Protocol(
            "Frame field 'jsonrpc' must equal '2.0'".into(),
        ));
    }

    if let Some(method) = obj.get("method").and_then(Value::as_str) {
        if method == "progress" {
            let params = obj
                .get("params")
                .cloned()
                .ok_or_else(|| SidecarError::Protocol("Missing progress params".into()))?;
            let event: RpcProgressEvent = serde_json::from_value(params)?;
            return Ok(IncomingRpcFrame::Progress(event));
        }
        return Err(SidecarError::Protocol(format!(
            "Unsupported notification method '{method}'"
        )));
    }

    if let Some(err_val) = obj.get("error") {
        let error: RpcErrorPayload = serde_json::from_value(err_val.clone())?;
        let id = obj.get("id").and_then(value_id_to_string);
        return Ok(IncomingRpcFrame::Error { id, error });
    }

    if let Some(result) = obj.get("result") {
        let id = obj
            .get("id")
            .and_then(value_id_to_string)
            .ok_or_else(|| SidecarError::Protocol("Response frame missing valid 'id'".into()))?;
        return Ok(IncomingRpcFrame::Response {
            id,
            result: result.clone(),
        });
    }

    Err(SidecarError::Protocol(
        "Frame did not match response, error, or progress notification".into(),
    ))
}

pub fn resolve_repo_root() -> PathBuf {
    if let Ok(explicit) = env::var("KENTHY_REPO_ROOT") {
        let candidate = PathBuf::from(explicit);
        if candidate.join("engine").join("rpc_server.py").is_file() {
            return candidate;
        }
    }

    if let Ok(cwd) = env::current_dir() {
        if cwd.join("engine").join("rpc_server.py").is_file() {
            return cwd;
        }
        if let Some(parent) = cwd.parent() {
            if parent.join("engine").join("rpc_server.py").is_file() {
                return parent.to_path_buf();
            }
        }
    }

    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    if let Some(parent) = manifest_dir.parent() {
        if parent.join("engine").join("rpc_server.py").is_file() {
            return parent.to_path_buf();
        }
    }

    env::current_dir().unwrap_or(manifest_dir)
}

pub fn resolve_python_executable(repo_root: &Path) -> PathBuf {
    if let Ok(explicit) = env::var("KENTHY_PYTHON") {
        let trimmed = explicit.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }

    #[cfg(windows)]
    let venv_python = repo_root.join(".venv").join("Scripts").join("python.exe");
    #[cfg(not(windows))]
    let venv_python = repo_root.join(".venv").join("bin").join("python");

    if venv_python.is_file() {
        return venv_python;
    }

    PathBuf::from("python")
}

#[derive(Debug, Clone)]
pub struct SidecarConfig {
    pub python_override: Option<PathBuf>,
    pub args: Vec<String>,
    pub working_dir: PathBuf,
    pub data_dir: PathBuf,
}

impl SidecarConfig {
    pub fn default_for(data_dir: PathBuf) -> Self {
        let working_dir = resolve_repo_root();
        Self {
            python_override: None,
            args: vec!["-u".to_string(), "-m".to_string(), "engine.rpc_server".to_string()],
            working_dir,
            data_dir,
        }
    }

    pub fn packaged_for(data_dir: PathBuf, resource_dir: PathBuf) -> Self {
        let current_exe = env::current_exe().ok();
        let sidecar_path = resolve_packaged_sidecar(current_exe.as_deref(), &resource_dir);
        Self {
            python_override: Some(sidecar_path),
            args: vec![
                "--plugins-dir".to_string(),
                resource_dir
                    .join("engine")
                    .join("plugins")
                    .to_string_lossy()
                    .into_owned(),
                "--schema-path".to_string(),
                resource_dir
                    .join("schemas")
                    .join("plugin.schema.json")
                    .to_string_lossy()
                    .into_owned(),
            ],
            working_dir: resource_dir,
            data_dir,
        }
    }
}

fn resolve_packaged_sidecar(current_exe: Option<&Path>, resource_dir: &Path) -> PathBuf {
    let installed_name = format!("kenthy-engine{}", std::env::consts::EXE_SUFFIX);
    if let Some(installed_path) = current_exe
        .and_then(Path::parent)
        .map(|parent| parent.join(&installed_name))
    {
        if installed_path.is_file() {
            return installed_path;
        }
    }

    let target = env!("KENTHY_TARGET_TRIPLE");
    let staged_name = format!("kenthy-engine-{target}{}", std::env::consts::EXE_SUFFIX);
    resource_dir.join("binaries").join(staged_name)
}

type PendingSender = Sender<Result<Value, SidecarError>>;
type ProgressSink = Arc<dyn Fn(RpcProgressEvent) + Send + Sync>;

struct RunningSidecar {
    child: Child,
    pid: u32,
    #[cfg(windows)]
    _job: WindowsJob,
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    stdout_thread: Option<JoinHandle<()>>,
    stderr_thread: Option<JoinHandle<()>>,
}

pub struct SidecarManager {
    config: SidecarConfig,
    progress_sink: ProgressSink,
    pending: Arc<Mutex<HashMap<String, PendingSender>>>,
    state: Mutex<Option<RunningSidecar>>,
    lifecycle: Mutex<()>,
}

impl SidecarManager {
    pub fn new(config: SidecarConfig, progress_sink: ProgressSink) -> Self {
        Self {
            config,
            progress_sink,
            pending: Arc::new(Mutex::new(HashMap::new())),
            state: Mutex::new(None),
            lifecycle: Mutex::new(()),
        }
    }

    pub fn is_running(&self) -> bool {
        let mut guard = match self.state.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        if let Some(running) = guard.as_mut() {
            match running.child.try_wait() {
                Ok(None) => return true,
                _ => return false,
            }
        }
        false
    }

    pub fn start(&self) -> Result<u32, SidecarError> {
        let _lc = match self.lifecycle.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        self.start_locked()
    }

    fn start_locked(&self) -> Result<u32, SidecarError> {
        if let Some(existing) = self.state.lock().unwrap_or_else(|p| p.into_inner()).as_mut() {
            if matches!(existing.child.try_wait(), Ok(None)) {
                return Ok(existing.pid);
            }
        }

        // Clean up any exited handle before spawning anew.
        self.shutdown_locked();

        let python_path = self
            .config
            .python_override
            .clone()
            .unwrap_or_else(|| resolve_python_executable(&self.config.working_dir));

        let mut cmd = Command::new(&python_path);
        cmd.args(&self.config.args)
            .current_dir(&self.config.working_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .env("PYTHONUNBUFFERED", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1")
            .env("KENTHY_DATA_DIR", &self.config.data_dir);

        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);

        let mut child = cmd.spawn().map_err(|source| SidecarError::Spawn {
            program: python_path.display().to_string(),
            source,
        })?;
        let pid = child.id();

        #[cfg(windows)]
        let job = match WindowsJob::assign(&child) {
            Ok(job) => job,
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(SidecarError::Io(error));
            }
        };

        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| SidecarError::Protocol("Sidecar stdin pipe unavailable".into()))?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| SidecarError::Protocol("Sidecar stdout pipe unavailable".into()))?;
        let stderr = child
            .stderr
            .take()
            .ok_or_else(|| SidecarError::Protocol("Sidecar stderr pipe unavailable".into()))?;

        let pending_clone = Arc::clone(&self.pending);
        let sink_clone = Arc::clone(&self.progress_sink);
        let stdout_thread = thread::Builder::new()
            .name("kenthy-sidecar-stdout".to_string())
            .spawn(move || {
                let reader = BufReader::new(stdout);
                for line_result in reader.lines() {
                    let line = match line_result {
                        Ok(l) => l,
                        Err(err) => {
                            logging::log_error("sidecar", &format!("stdout read error: {err}"));
                            break;
                        }
                    };
                    let trimmed = line.trim();
                    if trimmed.is_empty() {
                        continue;
                    }
                    match parse_incoming_line(trimmed) {
                        Ok(IncomingRpcFrame::Progress(event)) => {
                            sink_clone(event);
                        }
                        Ok(IncomingRpcFrame::Response { id, result }) => {
                            let sender = pending_clone
                                .lock()
                                .unwrap_or_else(|p| p.into_inner())
                                .remove(&id);
                            if let Some(tx) = sender {
                                let _ = tx.send(Ok(result));
                            }
                        }
                        Ok(IncomingRpcFrame::Error { id, error }) => {
                            let err = SidecarError::Rpc {
                                code: error.code,
                                message: error.message,
                                data: error.data,
                            };
                            if let Some(req_id) = id {
                                let sender = pending_clone
                                    .lock()
                                    .unwrap_or_else(|p| p.into_inner())
                                    .remove(&req_id);
                                if let Some(tx) = sender {
                                    let _ = tx.send(Err(err));
                                } else {
                                    logging::log_error("sidecar", &err.to_string());
                                }
                            } else {
                                logging::log_error("sidecar", &err.to_string());
                            }
                        }
                        Err(err) => {
                            logging::log_error(
                                "sidecar",
                                &format!("invalid stdout frame: {err} | raw={trimmed}"),
                            );
                        }
                    }
                }

                // Drain all pending requests so callers fail fast on EOF.
                let mut map = pending_clone.lock().unwrap_or_else(|p| p.into_inner());
                for (req_id, tx) in map.drain() {
                    let _ = tx.send(Err(SidecarError::ChannelClosed { request_id: req_id }));
                }
            })
            .map_err(SidecarError::Io)?;

        let stderr_thread = thread::Builder::new()
            .name("kenthy-sidecar-stderr".to_string())
            .spawn(move || {
                let reader = BufReader::new(stderr);
                for line in reader.lines().map_while(Result::ok) {
                    logging::log_sidecar_stderr(&line);
                }
            })
            .map_err(SidecarError::Io)?;

        logging::log_info(
            "sidecar",
            &format!(
                "Spawned Python sidecar pid={pid} exe={}",
                python_path.display()
            ),
        );

        *self.state.lock().unwrap_or_else(|p| p.into_inner()) = Some(RunningSidecar {
            child,
            pid,
            #[cfg(windows)]
            _job: job,
            stdin: Arc::new(Mutex::new(Some(stdin))),
            stdout_thread: Some(stdout_thread),
            stderr_thread: Some(stderr_thread),
        });

        Ok(pid)
    }

    pub fn boot_timeout_ms(&self) -> u64 {
        SIDECAR_BOOT_TIMEOUT_MS
    }

    pub fn call(
        &self,
        method: &str,
        params: Value,
        timeout_ms: u64,
    ) -> Result<Value, SidecarError> {
        let request_id = Uuid::new_v4().to_string();
        self.call_with_id(request_id, method, params, timeout_ms)
    }

    pub fn call_with_id(
        &self,
        request_id: String,
        method: &str,
        params: Value,
        timeout_ms: u64,
    ) -> Result<Value, SidecarError> {
        let effective_timeout = if timeout_ms == 0 {
            DEFAULT_CALL_TIMEOUT_MS
        } else {
            timeout_ms
        };

        let stdin_arc = {
            let guard = self.state.lock().unwrap_or_else(|p| p.into_inner());
            let running = guard.as_ref().ok_or(SidecarError::NotRunning)?;
            Arc::clone(&running.stdin)
        };

        let (tx, rx): (PendingSender, Receiver<Result<Value, SidecarError>>) = mpsc::channel();
        self.pending
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .insert(request_id.clone(), tx);

        let payload = RpcRequest {
            jsonrpc: "2.0",
            id: request_id.clone(),
            method: method.to_string(),
            params,
        };
        let encoded = match serde_json::to_string(&payload) {
            Ok(s) => s,
            Err(err) => {
                self.pending
                    .lock()
                    .unwrap_or_else(|p| p.into_inner())
                    .remove(&request_id);
                return Err(SidecarError::Json(err));
            }
        };

        let write_result = {
            let mut stdin_guard = stdin_arc.lock().unwrap_or_else(|p| p.into_inner());
            match stdin_guard.as_mut() {
                Some(stdin) => stdin
                    .write_all(encoded.as_bytes())
                    .and_then(|()| stdin.write_all(b"\n"))
                    .and_then(|()| stdin.flush()),
                None => Err(std::io::Error::new(
                    std::io::ErrorKind::BrokenPipe,
                    "Sidecar stdin is closed",
                )),
            }
        };

        if let Err(err) = write_result {
            self.pending
                .lock()
                .unwrap_or_else(|p| p.into_inner())
                .remove(&request_id);
            return Err(SidecarError::Io(err));
        }

        // Wait outside all mutexes so concurrent calls and cancellations never deadlock.
        match rx.recv_timeout(Duration::from_millis(effective_timeout)) {
            Ok(result) => result,
            Err(mpsc::RecvTimeoutError::Timeout) => {
                self.pending
                    .lock()
                    .unwrap_or_else(|p| p.into_inner())
                    .remove(&request_id);
                Err(SidecarError::Timeout {
                    request_id,
                    timeout_ms: effective_timeout,
                })
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                self.pending
                    .lock()
                    .unwrap_or_else(|p| p.into_inner())
                    .remove(&request_id);
                Err(SidecarError::ChannelClosed { request_id })
            }
        }
    }

    pub fn cancel(&self, request_id: &str) -> Result<Value, SidecarError> {
        self.call(
            "system.cancel",
            json!({ "request_id": request_id }),
            5_000,
        )
    }

    pub fn restart(&self) -> Result<u32, SidecarError> {
        let _lc = match self.lifecycle.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        logging::log_info("sidecar", "Restarting Python sidecar");
        self.shutdown_locked();
        self.start_locked()
    }

    pub fn shutdown(&self) {
        let _lc = match self.lifecycle.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        };
        self.shutdown_locked();
    }

    fn shutdown_locked(&self) {
        let running = self.state.lock().unwrap_or_else(|p| p.into_inner()).take();
        let Some(mut running) = running else {
            return;
        };

        let pid = running.pid;
        // Close stdin first so the Python loop observes EOF and shuts down cleanly.
        {
            let mut stdin_guard = running.stdin.lock().unwrap_or_else(|p| p.into_inner());
            let _ = stdin_guard.take();
        }

        let deadline = Instant::now() + Duration::from_millis(SHUTDOWN_GRACE_MS);
        let mut exited = false;
        while Instant::now() < deadline {
            match running.child.try_wait() {
                Ok(Some(status)) => {
                    logging::log_info(
                        "sidecar",
                        &format!("Sidecar pid={pid} exited cleanly ({status})"),
                    );
                    exited = true;
                    break;
                }
                Ok(None) => thread::sleep(Duration::from_millis(40)),
                Err(err) => {
                    logging::log_warn("sidecar", &format!("try_wait error pid={pid}: {err}"));
                    break;
                }
            }
        }

        if !exited {
            logging::log_warn(
                "sidecar",
                &format!("Sidecar pid={pid} did not exit in grace window; killing"),
            );
            let _ = running.child.kill();
            let _ = running.child.wait();
        }

        #[cfg(windows)]
        // Kill descendants before joining readers that may still have inherited pipe handles.
        drop(running._job);

        if let Some(handle) = running.stdout_thread.take() {
            let _ = handle.join();
        }
        if let Some(handle) = running.stderr_thread.take() {
            let _ = handle.join();
        }
    }
}

impl Drop for SidecarManager {
    fn drop(&mut self) {
        self.shutdown();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use tempfile::TempDir;

    #[test]
    fn packaged_sidecar_prefers_executable_sibling_and_falls_back_to_resources() {
        let tmp = TempDir::new().expect("tempdir");
        let app_dir = tmp.path().join("app");
        let resource_dir = tmp.path().join("resources");
        let binaries_dir = resource_dir.join("binaries");
        std::fs::create_dir_all(&app_dir).expect("create app dir");
        std::fs::create_dir_all(&binaries_dir).expect("create binaries dir");

        let current_exe = app_dir.join("Kenthy.exe");
        let sibling = app_dir.join(format!("kenthy-engine{}", std::env::consts::EXE_SUFFIX));
        std::fs::write(&sibling, b"sidecar").expect("write sidecar sibling");
        let staged = binaries_dir.join(format!(
            "kenthy-engine-{}{}",
            env!("KENTHY_TARGET_TRIPLE"),
            std::env::consts::EXE_SUFFIX
        ));
        std::fs::write(&staged, b"staged").expect("write staged sidecar");

        assert_eq!(
            resolve_packaged_sidecar(Some(&current_exe), &resource_dir),
            sibling
        );

        std::fs::remove_file(&sibling).expect("remove sidecar sibling");
        assert_eq!(
            resolve_packaged_sidecar(Some(&current_exe), &resource_dir),
            staged
        );
    }

    #[test]
    fn parses_valid_rpc_frames() {
        let ok_line = r#"{"jsonrpc":"2.0","id":"req-1","result":{"status":"ok"}}"#;
        assert_eq!(
            parse_incoming_line(ok_line).expect("parse response"),
            IncomingRpcFrame::Response {
                id: "req-1".to_string(),
                result: json!({ "status": "ok" })
            }
        );

        let err_line = r#"{"jsonrpc":"2.0","id":"req-2","error":{"code":-32001,"message":"cancelled"}}"#;
        assert_eq!(
            parse_incoming_line(err_line).expect("parse error"),
            IncomingRpcFrame::Error {
                id: Some("req-2".to_string()),
                error: RpcErrorPayload {
                    code: -32001,
                    message: "cancelled".to_string(),
                    data: None,
                }
            }
        );

        let progress_line = r#"{"jsonrpc":"2.0","method":"progress","params":{"request_id":"req-3","percent":50,"message":"halfway"}}"#;
        assert_eq!(
            parse_incoming_line(progress_line).expect("parse progress"),
            IncomingRpcFrame::Progress(RpcProgressEvent {
                request_id: json!("req-3"),
                percent: 50.0,
                message: "halfway".to_string(),
                stage: None,
            })
        );

        assert!(parse_incoming_line("not-json").is_err());
        assert!(parse_incoming_line(r#"{"jsonrpc":"1.0","id":"x","result":{}}"#).is_err());
    }

    #[test]
    fn communicates_streams_progress_cancels_and_shuts_down_cleanly() {
        let tmp = TempDir::new().expect("tempdir");
        let repo_root = resolve_repo_root();
        let py = resolve_python_executable(&repo_root);

        // Minimal stdlib-only NDJSON responder so this test has zero pip dependencies in CI.
        let script = r#"
import json, sys, threading
events = {}
lock = threading.Lock()
wlock = threading.Lock()
def send(obj):
    with wlock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
def worker(rid, method, params, ev):
    if method == "system.health":
        send({"jsonrpc":"2.0","id":rid,"result":{"status":"ok","pid":1}})
    elif method == "system.demo_progress":
        send({"jsonrpc":"2.0","method":"progress","params":{"request_id":rid,"percent":0,"message":"start"}})
        for i in range(1, 21):
            if ev.wait(0.05):
                send({"jsonrpc":"2.0","id":rid,"error":{"code":-32001,"message":"cancelled"}})
                return
            send({"jsonrpc":"2.0","method":"progress","params":{"request_id":rid,"percent":i*5,"message":f"step {i}"}})
        send({"jsonrpc":"2.0","id":rid,"result":{"completed":True}})
    else:
        send({"jsonrpc":"2.0","id":rid,"error":{"code":-32601,"message":"unknown"}})
    with lock:
        events.pop(rid, None)
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    rid, method, params = req["id"], req["method"], req.get("params", {})
    if method == "system.cancel":
        tid = params["request_id"]
        with lock:
            ev = events.get(tid)
            matched = ev is not None
            if ev: ev.set()
        send({"jsonrpc":"2.0","id":rid,"result":{"request_id":tid,"cancelled":matched}})
    else:
        ev = threading.Event()
        with lock:
            events[rid] = ev
        threading.Thread(target=worker, args=(rid, method, params, ev), daemon=True).start()
"#;

        let config = SidecarConfig {
            python_override: Some(py),
            args: vec!["-u".to_string(), "-c".to_string(), script.to_string()],
            working_dir: tmp.path().to_path_buf(),
            data_dir: tmp.path().to_path_buf(),
        };

        let progress_count = Arc::new(AtomicUsize::new(0));
        let progress_count_clone = Arc::clone(&progress_count);
        let manager = Arc::new(SidecarManager::new(
            config,
            Arc::new(move |_event| {
                progress_count_clone.fetch_add(1, Ordering::SeqCst);
            }),
        ));

        manager.start().expect("start test sidecar");
        let health = manager
            .call("system.health", json!({}), 5_000)
            .expect("health call");
        assert_eq!(health["status"], "ok");

        let mgr_clone = Arc::clone(&manager);
        let handle = thread::spawn(move || {
            mgr_clone.call_with_id(
                "demo-cancel-1".to_string(),
                "system.demo_progress",
                json!({}),
                5_000,
            )
        });

        thread::sleep(Duration::from_millis(180));
        let cancel_res = manager
            .cancel("demo-cancel-1")
            .expect("cancel rpc should succeed");
        assert_eq!(cancel_res["cancelled"], true);

        let demo_err = handle
            .join()
            .expect("join thread")
            .expect_err("demo should return cancelled error");
        match demo_err {
            SidecarError::Rpc { code, .. } => assert_eq!(code, -32001),
            other => panic!("unexpected error: {other}"),
        }
        assert!(progress_count.load(Ordering::SeqCst) >= 1);

        manager.shutdown();
        assert!(!manager.is_running());
    }
}
