use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use thiserror::Error;
use uuid::Uuid;
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipArchive, ZipWriter};

pub const PROJECT_SCHEMA_VERSION: &str = "1.0.0";
const MAX_PROJECT_JSON_BYTES: u64 = 64 * 1024 * 1024; // 64 MiB safety cap

#[derive(Debug, Error)]
pub enum ProjectError {
    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),
    #[error("ZIP archive error: {0}")]
    Zip(#[from] zip::result::ZipError),
    #[error("JSON serialization error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("Invalid project archive: {0}")]
    Validation(String),
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct DatasetSeries {
    pub name: String,
    pub label: String,
    pub unit: String,
    pub values: Vec<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub uncertainty: Option<Vec<f64>>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct ScientificDataset {
    pub id: String,
    pub name: String,
    pub plugin_id: String,
    #[serde(default)]
    pub source_file: Option<String>,
    pub series: Vec<DatasetSeries>,
    pub outlier_mask: Vec<bool>,
    pub metadata: HashMap<String, Value>,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct KthProject {
    pub schema_version: String,
    pub app_version: String,
    pub name: String,
    pub active_plugin: Option<String>,
    pub datasets: Vec<ScientificDataset>,
    pub workspace_state: Value,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub plot_style: Option<Value>,
    pub created_at: String,
    pub updated_at: String,
}

pub fn validate_project(project: &KthProject) -> Result<(), ProjectError> {
    if project.schema_version != PROJECT_SCHEMA_VERSION {
        return Err(ProjectError::Validation(format!(
            "Unsupported schema_version '{}', expected '{}'",
            project.schema_version, PROJECT_SCHEMA_VERSION
        )));
    }
    if project.app_version.trim().is_empty() {
        return Err(ProjectError::Validation("app_version cannot be empty".into()));
    }
    if project.name.trim().is_empty() {
        return Err(ProjectError::Validation("project name cannot be empty".into()));
    }
    if !project.workspace_state.is_object() {
        return Err(ProjectError::Validation(
            "workspace_state must be a JSON object".into(),
        ));
    }
    if let Some(style) = &project.plot_style {
        if !style.is_object() {
            return Err(ProjectError::Validation(
                "plot_style must be a JSON object".into(),
            ));
        }
    }

    for dataset in &project.datasets {
        if dataset.id.trim().is_empty() || dataset.name.trim().is_empty() {
            return Err(ProjectError::Validation(
                "dataset id and name cannot be empty".into(),
            ));
        }
        let expected_len = dataset.outlier_mask.len();
        for series in &dataset.series {
            if series.values.iter().any(|v| !v.is_finite()) {
                return Err(ProjectError::Validation(format!(
                    "series '{}' in dataset '{}' contains non-finite values",
                    series.name, dataset.id
                )));
            }
            if let Some(unc) = &series.uncertainty {
                if unc.iter().any(|v| !v.is_finite()) {
                    return Err(ProjectError::Validation(format!(
                        "uncertainty for series '{}' in dataset '{}' contains non-finite values",
                        series.name, dataset.id
                    )));
                }
                if unc.len() != series.values.len() {
                    return Err(ProjectError::Validation(format!(
                        "uncertainty length mismatch in series '{}' of dataset '{}'",
                        series.name, dataset.id
                    )));
                }
            }
            if expected_len > 0 && series.values.len() != expected_len {
                return Err(ProjectError::Validation(format!(
                    "series '{}' length ({}) does not match outlier_mask length ({})",
                    series.name,
                    series.values.len(),
                    expected_len
                )));
            }
        }
    }

    Ok(())
}

fn temp_sibling_path(target: &Path) -> PathBuf {
    let parent = target.parent().unwrap_or_else(|| Path::new("."));
    let stem = target
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("project");
    parent.join(format!(".{stem}.{}.kenthy.tmp", Uuid::new_v4()))
}

pub fn save_kth_file(path: &Path, project: &KthProject) -> Result<(), ProjectError> {
    validate_project(project)?;
    let json_bytes = serde_json::to_vec_pretty(project)?;

    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent)?;
        }
    }

    let tmp_path = temp_sibling_path(path);
    let write_result = (|| -> Result<(), ProjectError> {
        let file = File::create(&tmp_path)?;
        let mut zip = ZipWriter::new(file);
        let options = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
        zip.start_file("project.json", options)?;
        zip.write_all(&json_bytes)?;
        let mut inner = zip.finish()?;
        inner.flush()?;
        inner.sync_all()?;
        Ok(())
    })();

    if let Err(err) = write_result {
        let _ = fs::remove_file(&tmp_path);
        return Err(err);
    }

    // On Windows, fs::rename replaces an existing target atomically on NTFS when supported;
    // if replace fails due to target existence on older configs, fall back safely.
    if let Err(rename_err) = fs::rename(&tmp_path, path) {
        if path.exists() {
            let backup_old = temp_sibling_path(path);
            if fs::rename(path, &backup_old).is_ok() {
                match fs::rename(&tmp_path, path) {
                    Ok(()) => {
                        let _ = fs::remove_file(&backup_old);
                        return Ok(());
                    }
                    Err(err2) => {
                        let _ = fs::rename(&backup_old, path);
                        let _ = fs::remove_file(&tmp_path);
                        return Err(ProjectError::Io(err2));
                    }
                }
            }
        }
        let _ = fs::remove_file(&tmp_path);
        return Err(ProjectError::Io(rename_err));
    }

    Ok(())
}

pub fn load_kth_file(path: &Path) -> Result<KthProject, ProjectError> {
    let file = File::open(path)?;
    let mut archive = ZipArchive::new(file)?;
    let entry = archive.by_name("project.json")?;
    if entry.size() > MAX_PROJECT_JSON_BYTES {
        return Err(ProjectError::Validation(
            "project.json exceeds maximum allowed size".into(),
        ));
    }

    let mut content = String::new();
    entry
        .take(MAX_PROJECT_JSON_BYTES + 1)
        .read_to_string(&mut content)?;

    let project: KthProject = serde_json::from_str(&content)?;
    validate_project(&project)?;
    Ok(project)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use tempfile::TempDir;

    fn sample_project(name: &str) -> KthProject {
        let mut metadata = HashMap::new();
        metadata.insert("sample_id".to_string(), json!("S-01"));

        KthProject {
            schema_version: PROJECT_SCHEMA_VERSION.to_string(),
            app_version: "0.1.0".to_string(),
            name: name.to_string(),
            active_plugin: None,
            datasets: vec![ScientificDataset {
                id: "ds-1".to_string(),
                name: "Demo Series".to_string(),
                plugin_id: "demo_plugin".to_string(),
                source_file: Some("sample.csv".to_string()),
                series: vec![DatasetSeries {
                    name: "x".to_string(),
                    label: "Position".to_string(),
                    unit: "nm".to_string(),
                    values: vec![1.0, 2.0, 3.0],
                    uncertainty: Some(vec![0.1, 0.1, 0.1]),
                }],
                outlier_mask: vec![false, false, true],
                metadata,
                created_at: "2026-12-21T15:00:00Z".to_string(),
            }],
            workspace_state: json!({ "theme": "dark" }),
            plot_style: None,
            created_at: "2026-12-21T15:00:00Z".to_string(),
            updated_at: "2026-12-21T15:05:00Z".to_string(),
        }
    }

    #[test]
    fn round_trips_and_overwrites_kenthy_file_atomically() {
        let dir = TempDir::new().expect("tempdir");
        let path = dir.path().join("experiment.kenthy");

        let original = sample_project("Experiment A");
        save_kth_file(&path, &original).expect("save original");
        let loaded = load_kth_file(&path).expect("load original");
        assert_eq!(loaded, original);

        let updated = sample_project("Experiment B");
        save_kth_file(&path, &updated).expect("overwrite existing");
        let reloaded = load_kth_file(&path).expect("load updated");
        assert_eq!(reloaded, updated);
    }

    #[test]
    fn rejects_non_finite_values() {
        let dir = TempDir::new().expect("tempdir");
        let path = dir.path().join("nan.kenthy");
        let mut proj = sample_project("NaN Test");
        proj.datasets[0].series[0].values[1] = f64::NAN;

        let err = save_kth_file(&path, &proj).expect_err("must reject NaN");
        assert!(matches!(err, ProjectError::Validation(_)));
        assert!(!path.exists());
    }

    #[test]
    fn rejects_corrupt_zip() {
        let dir = TempDir::new().expect("tempdir");
        let path = dir.path().join("corrupt.kenthy");
        fs::write(&path, b"not a zip archive").expect("write junk");

        assert!(load_kth_file(&path).is_err());
    }

    #[test]
    fn round_trips_plot_style_and_keeps_phase1_compat() {
        let dir = TempDir::new().expect("tempdir");
        let path = dir.path().join("styled.kenthy");

        let mut styled = sample_project("Styled Project");
        styled.active_plugin = Some("iv_dc".to_string());
        styled.workspace_state = json!({
            "active_view": "iv_dc",
            "iv_dc": {
                "analysisMode": "opv",
                "activeDatasetId": "ds-1",
                "seriesStyles": {
                    "ds-1": {
                        "color": "#0072B2",
                        "visible": false,
                        "label": "Control"
                    }
                },
                "vMin": -0.5,
                "vMax": 1.2
            }
        });
        styled.plot_style = Some(json!({
            "preset": "compact_paper",
            "palette": "paul_tol",
            "dpi": 600,
            "format": "SVG",
            "grid": false,
            "ticks_in": true,
        }));
        save_kth_file(&path, &styled).expect("save styled");
        let loaded = load_kth_file(&path).expect("load styled");
        assert_eq!(loaded.plot_style, styled.plot_style);
        assert_eq!(loaded.active_plugin, styled.active_plugin);
        assert_eq!(loaded.workspace_state, styled.workspace_state);
        assert_eq!(loaded.datasets, styled.datasets);

        // Phase 1 JSON without plot_style must still deserialize cleanly.
        let legacy_json = r#"{
            "schema_version": "1.0.0",
            "app_version": "0.1.0",
            "name": "Legacy Phase 1",
            "active_plugin": null,
            "datasets": [],
            "workspace_state": {},
            "created_at": "2026-12-21T15:00:00Z",
            "updated_at": "2026-12-21T15:00:00Z"
        }"#;
        let legacy: KthProject = serde_json::from_str(legacy_json).expect("deserialize legacy");
        assert!(legacy.plot_style.is_none());
        validate_project(&legacy).expect("legacy must validate");
    }

    #[test]
    fn rejects_incomplete_project_archive_and_unsupported_version() {
        let dir = TempDir::new().expect("tempdir");
        assert!(matches!(
            load_kth_file(&dir.path().join("missing.kenthy")),
            Err(ProjectError::Io(_))
        ));
        let path = dir.path().join("incomplete.kenthy");
        let file = File::create(&path).expect("create archive");
        let mut archive = ZipWriter::new(file);
        archive
            .start_file("project.json", SimpleFileOptions::default())
            .expect("start project entry");
        archive
            .write_all(br#"{"name":"incomplete"}"#)
            .expect("write incomplete project");
        archive.finish().expect("finish archive");
        assert!(matches!(
            load_kth_file(&path),
            Err(ProjectError::Json(_))
        ));

        let mut incompatible = sample_project("Future");
        incompatible.schema_version = "2.0.0".to_string();
        let err = validate_project(&incompatible).expect_err("reject future schema");
        assert!(matches!(err, ProjectError::Validation(_)));
    }
}
