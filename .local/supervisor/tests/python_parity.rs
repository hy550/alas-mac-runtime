//! Checks against the real Python side. Runs only with ALAS_ROOT set to the
//! ALAS folder (the Mac test script does that); skipped otherwise.
use alas_supervisor::{env, layout::Layout, pidfile::PidRecord, procinfo::SystemProbe};
use std::collections::BTreeMap;
use std::process::Command;

fn layout() -> Option<Layout> {
    std::env::var("ALAS_ROOT").ok().and_then(|r| std::path::Path::new(&r).canonicalize().ok()).map(Layout::new)
}

fn python(layout: &Layout, code: &str) -> String {
    let out = Command::new(layout.python()).arg("-c").arg(code).current_dir(&layout.root)
        .env("PYTHONNOUSERSITE", "1").output().expect("run ALAS python");
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    String::from_utf8(out.stdout).unwrap()
}

#[test]
fn env_matches_alas_env_py() {
    let Some(layout) = layout() else { return };
    let out = Command::new(layout.python()).arg(layout.local().join("alas_env.py")).arg("--print")
        .output().expect("alas_env.py --print");
    let py: BTreeMap<String, String> = String::from_utf8_lossy(&out.stdout).lines()
        .filter_map(|l| l.split_once('=')).map(|(k, v)| (k.into(), v.into())).collect();
    let (rust, warning) = env::load_from_disk(&layout.root);
    assert_eq!(warning.is_some(), !out.stderr.is_empty());
    assert_eq!(rust, py);
}

#[test]
fn defaults_match_alas_env_py() {
    let Some(layout) = layout() else { return };
    let text = python(&layout, "import sys; sys.path.insert(0, '.local'); import alas_env\n\
                                for k, v in alas_env.DEFAULTS.items(): print(k + '=' + v)");
    let py: Vec<(String, String)> = text.lines().filter_map(|l| l.split_once('='))
        .map(|(k, v)| (k.into(), v.into())).collect();
    let rust: Vec<(String, String)> = env::DEFAULTS.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
    assert_eq!(rust, py);
}

#[test]
fn live_pidfile_agrees_with_python_launcher() {
    let Some(layout) = layout() else { return };
    let py = python(&layout, "import sys; sys.path.insert(0, '.local')\n\
                              import importlib.util as u\n\
                              s = u.spec_from_file_location('bg', '.local/alas-background.py'); m = u.module_from_spec(s); s.loader.exec_module(m)\n\
                              p = m.running_process(); print(p.pid if p else 'none')");
    let rust = PidRecord::read(&layout.pidfile())
        .filter(|r| r.is_live_gui(&layout.gui(), &SystemProbe))
        .map(|r| r.pid.to_string()).unwrap_or_else(|| "none".into());
    assert_eq!(rust, py.trim());
    eprintln!("live ALAS according to both launchers: {rust}");
}

#[test]
fn cmdline_matches_psutil_for_live_alas() {
    let Some(layout) = layout() else { return };
    let Some(rec) = PidRecord::read(&layout.pidfile()) else { return };
    use alas_supervisor::procinfo::ProcProbe;
    let Some(args) = SystemProbe.cmdline(rec.pid) else { return };
    let py = python(&layout, &format!("import psutil, json; print(json.dumps(psutil.Process({}).cmdline()))", rec.pid));
    let py: Vec<String> = serde_json::from_str(py.trim()).unwrap();
    assert_eq!(args, py);
}
