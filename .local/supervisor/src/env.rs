//! Environment for gui.py, the same as .local/alas_env.py child_environment():
//! variables from .local/alas-env.json "env" (all strings) with {ROOT}, {LOCAL}
//! and {HOME} expanded, falling back to DEFAULTS with a warning; the file's
//! PYTHONPATH goes in front of any PYTHONPATH already set.
use std::collections::BTreeMap;
use std::path::Path;

/// Keep identical to DEFAULTS in .local/alas_env.py (a test on the Mac checks it).
pub const DEFAULTS: [(&str, &str); 8] = [
    ("PATH", "{LOCAL}/env/bin:{LOCAL}/platform-tools:/usr/bin:/bin:/usr/sbin:/sbin"),
    ("HOME", "{HOME}"),
    ("MPLCONFIGDIR", "{LOCAL}/matplotlib"),
    ("PYTHONNOUSERSITE", "1"),
    ("OMP_NUM_THREADS", "2"),
    ("OPENBLAS_NUM_THREADS", "2"),
    ("MXNET_CPU_WORKER_NTHREADS", "1"),
    ("PYTHONPATH", "{LOCAL}/ocr_hook"),
];

pub type Env = BTreeMap<String, String>;

fn parse(text: &str) -> Result<Env, String> {
    let v: serde_json::Value = serde_json::from_str(text).map_err(|e| e.to_string())?;
    let env = v.get("env").ok_or("'env' missing")?;
    let map = env.as_object().ok_or("'env' must map names to strings")?;
    let mut out = Env::new();
    for (k, v) in map {
        out.insert(k.clone(), v.as_str().ok_or("'env' must map names to strings")?.to_owned());
    }
    Ok(out)
}

fn expand(value: &str, root: &Path, home: &str) -> String {
    let root = root.to_string_lossy();
    value.replace("{ROOT}", &root)
        .replace("{LOCAL}", &format!("{root}/.local"))
        .replace("{HOME}", home)
}

/// Configured variables, and a warning if the built-in defaults had to be used.
pub fn load(root: &Path, file_text: Result<String, std::io::Error>, home: &str) -> (Env, Option<String>) {
    let file = root.join(".local/alas-env.json");
    let (raw, warning) = match file_text.map_err(|e| e.to_string()).and_then(|t| parse(&t)) {
        Ok(env) => (env, None),
        Err(err) => (
            DEFAULTS.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect(),
            Some(format!("ALAS: {} unusable ({err}); using built-in defaults", file.display())),
        ),
    };
    (raw.into_iter().map(|(k, v)| (k, expand(&v, root, home))).collect(), warning)
}

/// Path.home(): $HOME if set (even empty), else the passwd entry.
pub fn home() -> String {
    if let Some(h) = std::env::var_os("HOME") {
        return h.to_string_lossy().into_owned();
    }
    unsafe {
        let pw = libc::getpwuid(libc::getuid());
        if pw.is_null() || (*pw).pw_dir.is_null() {
            return String::new();
        }
        std::ffi::CStr::from_ptr((*pw).pw_dir).to_string_lossy().into_owned()
    }
}

pub fn load_from_disk(root: &Path) -> (Env, Option<String>) {
    let home = home();
    load(root, std::fs::read_to_string(root.join(".local/alas-env.json")), &home)
}

/// The full environment for the child: parent's variables, then the loaded ones.
pub fn child_environment(parent: impl IntoIterator<Item = (String, String)>, mut loaded: Env) -> Env {
    let mut env: Env = parent.into_iter().collect();
    if let (Some(mine), Some(theirs)) = (loaded.get("PYTHONPATH").cloned(), env.get("PYTHONPATH")) {
        if !mine.is_empty() && !theirs.is_empty() {
            loaded.insert("PYTHONPATH".into(), format!("{mine}:{theirs}"));
        }
    }
    env.extend(loaded);
    env
}

/// The PYTHONPATH the child gets: the file's in front of the inherited one.
pub fn merged_pythonpath(mine: &str, theirs: Option<&std::ffi::OsStr>) -> std::ffi::OsString {
    match theirs {
        Some(t) if !mine.is_empty() && !t.is_empty() => {
            let mut v = std::ffi::OsString::from(mine);
            v.push(":");
            v.push(t);
            v
        }
        _ => mine.into(),
    }
}

/// Apply loaded variables to a Command that otherwise inherits our environment.
pub fn apply_to(cmd: &mut std::process::Command, mut loaded: Env, inherited_pythonpath: Option<std::ffi::OsString>) {
    if let Some(mine) = loaded.remove("PYTHONPATH") {
        cmd.env("PYTHONPATH", merged_pythonpath(&mine, inherited_pythonpath.as_deref()));
    }
    cmd.envs(&loaded);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn io_err() -> Result<String, std::io::Error> {
        Err(std::io::Error::new(std::io::ErrorKind::NotFound, "missing"))
    }

    #[test]
    fn reads_and_expands_the_file() {
        let text = r#"{"_comment": "x", "env": {"PATH": "{LOCAL}/env/bin:/bin", "HOME": "{HOME}", "A": "{ROOT}/x", "ALAS_OCR_BACKEND": "onnx"}}"#;
        let (env, warn) = load(Path::new("/u/alas"), Ok(text.into()), "/Users/y");
        assert!(warn.is_none());
        assert_eq!(env["PATH"], "/u/alas/.local/env/bin:/bin");
        assert_eq!(env["HOME"], "/Users/y");
        assert_eq!(env["A"], "/u/alas/x");
        assert_eq!(env["ALAS_OCR_BACKEND"], "onnx");
    }

    #[test]
    fn falls_back_to_defaults() {
        for text in [io_err(), Ok("not json".into()), Ok("[]".into()), Ok("{}".into()),
                     Ok(r#"{"env": []}"#.into()), Ok(r#"{"env": {"A": 1}}"#.into())] {
            let (env, warn) = load(Path::new("/u/alas"), text, "/h");
            assert!(warn.unwrap().contains("using built-in defaults"));
            assert_eq!(env.len(), DEFAULTS.len());
            assert_eq!(env["PYTHONPATH"], "/u/alas/.local/ocr_hook");
        }
    }

    #[test]
    fn pythonpath_goes_in_front() {
        let loaded: Env = [("PYTHONPATH".to_string(), "/hook".to_string()), ("X".into(), "1".into())].into();
        let env = child_environment([("PYTHONPATH".to_string(), "/old".to_string()), ("X".into(), "0".into()),
                                     ("KEEP".into(), "k".into())], loaded.clone());
        assert_eq!(env["PYTHONPATH"], "/hook:/old");
        assert_eq!(env["X"], "1");
        assert_eq!(env["KEEP"], "k");
        assert_eq!(child_environment(Vec::new(), loaded)["PYTHONPATH"], "/hook");
        use std::ffi::OsStr;
        assert_eq!(merged_pythonpath("/hook", Some(OsStr::new("/old"))), "/hook:/old");
        assert_eq!(merged_pythonpath("/hook", Some(OsStr::new(""))), "/hook");
        assert_eq!(merged_pythonpath("/hook", None), "/hook");
        assert_eq!(merged_pythonpath("", Some(OsStr::new("/old"))), "");
    }

    #[test]
    fn home_falls_back_to_passwd() {
        assert!(!home().is_empty());
    }
}
