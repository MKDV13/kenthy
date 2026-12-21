use chrono::Utc;
use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::panic;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

pub const MAX_LOG_BYTES: u64 = 1_048_576; // 1 MiB
pub const BACKUP_COUNT: usize = 3;

static LOGGER: OnceLock<AppLogger> = OnceLock::new();
static PANIC_HOOK_INSTALLED: OnceLock<()> = OnceLock::new();

pub struct AppLogger {
    log_path: PathBuf,
    max_bytes: u64,
    backup_count: usize,
    lock: Mutex<()>,
}

impl AppLogger {
    pub fn new(log_path: PathBuf, max_bytes: u64, backup_count: usize) -> Self {
        Self {
            log_path,
            max_bytes,
            backup_count,
            lock: Mutex::new(()),
        }
    }

    pub fn write(&self, level: &str, target: &str, message: &str) {
        let timestamp = Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true);
        let line = format!("{timestamp} [{level}] [{target}] {message}\n");

        let _guard = match self.lock.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        };

        if let Some(parent) = self.log_path.parent() {
            let _ = fs::create_dir_all(parent);
        }

        if let Err(err) = self.rotate_if_needed(line.len() as u64) {
            eprintln!("[kenthy.logging] rotation error: {err}");
        }

        match OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.log_path)
        {
            Ok(mut file) => {
                let _ = file.write_all(line.as_bytes());
                let _ = file.flush();
            }
            Err(err) => {
                eprintln!("[kenthy.logging] failed to write {:?}: {err}", self.log_path);
            }
        }
    }

    fn rotate_if_needed(&self, incoming_bytes: u64) -> std::io::Result<()> {
        if self.max_bytes == 0 || self.backup_count == 0 {
            return Ok(());
        }
        let current_len = match fs::metadata(&self.log_path) {
            Ok(meta) => meta.len(),
            Err(_) => return Ok(()),
        };
        if current_len.saturating_add(incoming_bytes) <= self.max_bytes {
            return Ok(());
        }

        for idx in (1..=self.backup_count).rev() {
            let dst = backup_path(&self.log_path, idx);
            if idx == self.backup_count {
                let _ = fs::remove_file(&dst);
            } else {
                let src = backup_path(&self.log_path, idx);
                let next_dst = backup_path(&self.log_path, idx + 1);
                if src.exists() {
                    let _ = fs::rename(&src, &next_dst);
                }
            }
        }

        let first_backup = backup_path(&self.log_path, 1);
        if self.log_path.exists() {
            let _ = fs::remove_file(&first_backup);
            fs::rename(&self.log_path, &first_backup)?;
        }
        // Ensure a fresh empty log file exists right away.
        File::create(&self.log_path)?;
        Ok(())
    }
}

fn backup_path(base: &Path, index: usize) -> PathBuf {
    let mut name = base
        .file_name()
        .map(|s| s.to_os_string())
        .unwrap_or_else(|| "app.log".into());
    name.push(format!(".{index}"));
    base.with_file_name(name)
}

pub fn init_logging(data_dir: &Path) -> PathBuf {
    let logs_dir = data_dir.join("logs");
    if let Err(err) = fs::create_dir_all(&logs_dir) {
        eprintln!("[kenthy.logging] could not create logs dir {:?}: {err}", logs_dir);
    }
    let log_path = logs_dir.join("app.log");

    let _ = LOGGER.get_or_init(|| AppLogger::new(log_path, MAX_LOG_BYTES, BACKUP_COUNT));

    PANIC_HOOK_INSTALLED.get_or_init(|| {
        let default_hook = panic::take_hook();
        panic::set_hook(Box::new(move |info| {
            let payload = if let Some(s) = info.payload().downcast_ref::<&str>() {
                (*s).to_string()
            } else if let Some(s) = info.payload().downcast_ref::<String>() {
                s.clone()
            } else {
                "non-string panic payload".to_string()
            };
            let location = info
                .location()
                .map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column()))
                .unwrap_or_else(|| "unknown".to_string());
            log_error("panic", &format!("PANIC at {location}: {payload}"));
            default_hook(info);
        }));
    });

    log_info("app", "Kenthy desktop logger initialized");
    logs_dir
}

pub fn log_info(target: &str, message: &str) {
    if let Some(logger) = LOGGER.get() {
        logger.write("INFO", target, message);
    } else {
        eprintln!("[INFO] [{target}] {message}");
    }
}

pub fn log_warn(target: &str, message: &str) {
    if let Some(logger) = LOGGER.get() {
        logger.write("WARN", target, message);
    } else {
        eprintln!("[WARN] [{target}] {message}");
    }
}

pub fn log_error(target: &str, message: &str) {
    if let Some(logger) = LOGGER.get() {
        logger.write("ERROR", target, message);
    } else {
        eprintln!("[ERROR] [{target}] {message}");
    }
}

pub fn log_sidecar_stderr(line: &str) {
    if let Some(logger) = LOGGER.get() {
        logger.write("STDERR", "sidecar", line);
    } else {
        eprintln!("[STDERR] [sidecar] {line}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    #[test]
    fn writes_utf8_and_rotates_log_files() {
        let dir = TempDir::new().expect("tempdir");
        let log_path = dir.path().join("app.log");
        let logger = AppLogger::new(log_path.clone(), 220, 3);

        for idx in 0..10 {
            logger.write("INFO", "test", &format!("entry-{idx} científico αβγ"));
        }

        let current = fs::read_to_string(&log_path).expect("read current log");
        assert!(current.contains("científico"));
        assert!(backup_path(&log_path, 1).exists());
        assert!(backup_path(&log_path, 2).exists());
        assert!(!backup_path(&log_path, 4).exists());
    }
}
