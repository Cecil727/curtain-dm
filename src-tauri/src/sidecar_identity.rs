//! 当前桌面壳所期望的后端构建和目录。

use serde::Deserialize;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

#[derive(Clone, Debug, Deserialize)]
pub(crate) struct SidecarIdentity {
    pub mode: String,
    pub artifact: PathBuf,
    pub build: String,
    pub data_dir: PathBuf,
    pub resources_dir: PathBuf,
}

impl SidecarIdentity {
    pub fn capture(artifact: PathBuf, packaged: bool) -> Result<Self, String> {
        let root = if packaged {
            std::env::current_exe()
                .map_err(|error| error.to_string())?
                .parent()
                .ok_or("无法推导安装资源目录")?
                .to_path_buf()
        } else {
            artifact
                .parent()
                .ok_or("无法推导开发资源目录")?
                .to_path_buf()
        };
        let default_data = if packaged {
            std::env::var_os("LOCALAPPDATA")
                .map(PathBuf::from)
                .unwrap_or_else(std::env::temp_dir)
                .join("Curtain")
                .join("data")
        } else {
            artifact.join(".userdata")
        };
        let data_dir = directory_override("CURTAIN_DATA_DIR", default_data);
        let resources_dir = directory_override("CURTAIN_RESOURCES_DIR", root.join("resources"));
        let build =
            build_stamp(&artifact, packaged).map_err(|e| format!("读取后端构建指纹失败：{e}"))?;
        Ok(Self {
            mode: if packaged { "prod" } else { "dev" }.into(),
            artifact,
            build,
            data_dir,
            resources_dir,
        })
    }

    pub fn mismatch(&self, actual: &Self) -> Option<&'static str> {
        if self.mode != actual.mode {
            Some("开发版和安装版的运行模式不同")
        } else if self.build != actual.build || !same_path(&self.artifact, &actual.artifact) {
            Some("后端构建不同，需要退出旧实例")
        } else if !same_path(&self.data_dir, &actual.data_dir) {
            Some("档案数据目录不同")
        } else if !same_path(&self.resources_dir, &actual.resources_dir) {
            Some("应用的资源目录不同")
        } else {
            None
        }
    }
}

fn directory_override(name: &str, default: PathBuf) -> PathBuf {
    std::env::var(name)
        .ok()
        .filter(|path| !path.trim().is_empty())
        .map(|path| PathBuf::from(path.trim()))
        .map(|path| {
            if path.is_absolute() {
                path
            } else {
                std::env::current_dir().unwrap_or_default().join(path)
            }
        })
        .unwrap_or(default)
}

fn same_path(left: &Path, right: &Path) -> bool {
    let left = fs::canonicalize(left).unwrap_or_else(|_| left.to_path_buf());
    let right = fs::canonicalize(right).unwrap_or_else(|_| right.to_path_buf());
    if cfg!(windows) {
        left.to_string_lossy().to_lowercase() == right.to_string_lossy().to_lowercase()
    } else {
        left == right
    }
}

fn collect_source_files(dir: &Path, files: &mut Vec<PathBuf>) -> io::Result<()> {
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let path = entry.path();
        if entry.file_type()?.is_dir() {
            collect_source_files(&path, files)?;
        } else if matches!(
            path.extension().and_then(|ext| ext.to_str()),
            Some("py" | "md" | "json")
        ) && path.is_file()
        {
            files.push(path);
        }
    }
    Ok(())
}

fn build_stamp(artifact: &Path, packaged: bool) -> io::Result<String> {
    let mut files = Vec::new();
    if packaged {
        files.push(artifact.to_path_buf());
    } else {
        collect_source_files(&artifact.join("app"), &mut files)?;
        files.extend(
            [artifact.join("pyproject.toml"), artifact.join("uv.lock")]
                .into_iter()
                .filter(|path| path.is_file()),
        );
        files.sort_by_cached_key(|path| path.to_string_lossy().replace('\\', "/"));
    }

    // 两个进程使用相同的路径、文件大小与修改时间生成构建指纹。
    let mut stamp = 0xcbf29ce484222325_u64;
    for path in files {
        let metadata = fs::metadata(&path)?;
        let modified = metadata
            .modified()?
            .duration_since(UNIX_EPOCH)
            .map_err(io::Error::other)?;
        let name = if packaged {
            "sidecar".to_string()
        } else {
            path.strip_prefix(artifact)
                .map_err(io::Error::other)?
                .to_string_lossy()
                .replace('\\', "/")
        };
        for byte in format!("{name}\t{}\t{}\n", metadata.len(), modified.as_nanos()).bytes() {
            stamp = (stamp ^ u64::from(byte)).wrapping_mul(0x100000001b3);
        }
    }
    Ok(format!("{stamp:016x}"))
}
