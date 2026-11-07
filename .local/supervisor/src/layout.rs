//! File locations, all relative to the ALAS folder.
use std::path::{Path, PathBuf};

pub const PORT: u16 = 22267;

#[derive(Clone, Debug)]
pub struct Layout {
    pub root: PathBuf,
}

impl Layout {
    pub fn new(root: impl Into<PathBuf>) -> Self {
        Layout { root: root.into() }
    }

    /// The ALAS folder that holds this binary: <root>/.local/bin/alas-supervisor
    /// or <root>/.local/supervisor/target/<profile>/alas-supervisor.
    pub fn from_exe(exe: &Path) -> Option<Self> {
        exe.ancestors()
            .find(|dir| dir.file_name().map(|n| n == ".local").unwrap_or(false))
            .and_then(|local| local.parent())
            .map(Layout::new)
    }

    pub fn local(&self) -> PathBuf { self.root.join(".local") }
    pub fn pidfile(&self) -> PathBuf { self.local().join("alas-background.json") }
    pub fn lockfile(&self) -> PathBuf { self.local().join("alas-background.lock") }
    pub fn logfile(&self) -> PathBuf { self.local().join("alas-background.log") }
    pub fn env_file(&self) -> PathBuf { self.local().join("alas-env.json") }
    /// The watchdog's own {"pid", "created"}, while `supervise` runs.
    pub fn supervisor_file(&self) -> PathBuf { self.local().join("alas-supervisor.json") }
    pub fn supervisor_log(&self) -> PathBuf { self.local().join("alas-supervisor.log") }
    pub fn python(&self) -> PathBuf { self.local().join("env/bin/python") }
    pub fn gui(&self) -> PathBuf { self.root.join("gui.py") }
    pub fn running_alas(&self) -> PathBuf { self.root.join("config/runningalas") }
    pub fn reload_alas(&self) -> PathBuf { self.root.join("config/reloadalas") }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_root_from_binary_location() {
        let a = Layout::from_exe(Path::new("/u/alas/.local/bin/alas-supervisor")).unwrap();
        assert_eq!(a.root, Path::new("/u/alas"));
        let b = Layout::from_exe(Path::new("/u/alas/.local/supervisor/target/release/alas-supervisor")).unwrap();
        assert_eq!(b.root, Path::new("/u/alas"));
        assert!(Layout::from_exe(Path::new("/usr/bin/x")).is_none());
        assert_eq!(b.pidfile(), Path::new("/u/alas/.local/alas-background.json"));
    }
}
