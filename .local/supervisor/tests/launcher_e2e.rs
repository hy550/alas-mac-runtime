//! start/stop against a fake gui.py on a spare port, in a temporary ALAS folder.
//! The real ALAS (port 22267) is never touched.
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::time::{Duration, Instant};

const FAKE_GUI: &str = r#"
import http.server, os, signal, subprocess, sys, threading, time
port = int(sys.argv[sys.argv.index('--port') + 1])
mode = open('fake_mode').read().strip() if os.path.exists('fake_mode') else ''
if mode == 'crash':
    sys.exit(3)
if mode == 'ignore-term':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
worker = subprocess.Popen([sys.executable, '-c',
    'import signal, time\n' + ('signal.signal(signal.SIGTERM, signal.SIG_IGN)\n' if mode == 'ignore-term' else '') +
    'time.sleep(600)'])
open('worker.pid', 'w').write(str(worker.pid))
open('fds.txt', 'w').write(' '.join(sorted(os.listdir('/dev/fd'), key=int)))
open('env.txt', 'w').write(os.environ.get('MARKER', '') + '|' + os.environ.get('PYTHONPATH', ''))
def on_term(*_):
    worker.terminate(); worker.wait(); os._exit(0)
if mode != 'ignore-term':
    signal.signal(signal.SIGTERM, on_term)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'ok')
    def log_message(self, *a): pass
time.sleep(0.5)
http.server.HTTPServer(('127.0.0.1', port), H).serve_forever()
"#;

fn real_python() -> PathBuf {
    if let Ok(root) = std::env::var("ALAS_ROOT") {
        return Path::new(&root).join(".local/env/bin/python");
    }
    let out = Command::new("sh").args(["-c", "command -v python3"]).output().unwrap();
    PathBuf::from(String::from_utf8(out.stdout).unwrap().trim())
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port()
}

struct Fake {
    root: PathBuf,
    port: u16,
}

impl Fake {
    fn new(name: &str, mode: &str) -> Fake {
        let root = std::env::temp_dir().join(format!("sup-e2e-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(root.join(".local/env/bin")).unwrap();
        std::fs::create_dir_all(root.join("config")).unwrap();
        // A wrapper, not a symlink, so a conda/venv python still finds its own prefix.
        let wrapper = root.join(".local/env/bin/python");
        std::fs::write(&wrapper, format!("#!/bin/sh\nexec '{}' \"$@\"\n", real_python().display())).unwrap();
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&wrapper, std::fs::Permissions::from_mode(0o755)).unwrap();
        std::fs::write(root.join("gui.py"), FAKE_GUI).unwrap();
        std::fs::write(root.join("fake_mode"), mode).unwrap();
        std::fs::write(root.join(".local/alas-env.json"),
                       r#"{"env": {"MARKER": "from-env-file", "PYTHONPATH": "{LOCAL}/ocr_hook"}}"#).unwrap();
        Fake { root: root.canonicalize().unwrap(), port: free_port() }
    }

    fn run(&self, args: &[&str]) -> Output {
        let port = self.port.to_string();
        let root = self.root.to_string_lossy().into_owned();
        let mut all = vec!["--root", &root, "--port", &port, "--stop-timeout", "2"];
        all.extend_from_slice(args);
        Command::new(env!("CARGO_BIN_EXE_alas-supervisor")).args(&all).output().unwrap()
    }

    fn worker(&self) -> i32 {
        std::fs::read_to_string(self.root.join("worker.pid")).unwrap().trim().parse().unwrap()
    }
}

impl Drop for Fake {
    fn drop(&mut self) {
        let _ = self.run(&["stop"]);
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

fn text(o: &Output) -> String {
    format!("{}{}", String::from_utf8_lossy(&o.stdout), String::from_utf8_lossy(&o.stderr))
}

fn alive(pid: i32) -> bool {
    // A zombie (exited, not yet reaped) counts as gone.
    use alas_supervisor::procinfo::{ProcProbe, SystemProbe};
    SystemProbe.start_time(pid).is_some() && !SystemProbe.is_zombie(pid)
}

fn wait_dead(pid: i32) -> bool {
    let deadline = Instant::now() + Duration::from_secs(5);
    while Instant::now() < deadline {
        if !alive(pid) { return true; }
        std::thread::sleep(Duration::from_millis(50));
    }
    false
}

#[test]
fn start_stop_cycle() {
    let f = Fake::new("cycle", "");
    let out = f.run(&["start", "--no-browser"]);
    assert!(out.status.success(), "{}", text(&out));
    assert!(text(&out).contains("ALAS is running in the background (PID "), "{}", text(&out));
    let saved = std::fs::read_to_string(f.root.join(".local/alas-background.json")).unwrap();
    assert!(saved.starts_with("{\"pid\": "), "{saved}");
    // The child got .local/alas-env.json with {LOCAL} expanded.
    let env = std::fs::read_to_string(f.root.join("env.txt")).unwrap();
    assert!(env.starts_with(&format!("from-env-file|{}/.local/ocr_hook", f.root.display())), "{env}");
    assert!(f.run(&["status"]).status.success());
    let again = f.run(&["start", "--no-browser"]);
    assert!(again.status.success());
    assert_eq!(text(&again).lines().next(), text(&out).lines().next(), "second start must find the same PID");
    let worker = f.worker();
    assert!(alive(worker));
    let stop = f.run(&["stop"]);
    assert!(stop.status.success(), "{}", text(&stop));
    assert!(text(&stop).contains("ALAS stopped."));
    assert!(wait_dead(worker), "worker {worker} survived stop");
    assert!(!f.root.join(".local/alas-background.json").exists());
    assert!(!alas_supervisor::launcher::port_in_use(f.port));
    assert!(text(&f.run(&["stop"])).contains("ALAS is already stopped."));
    assert_eq!(f.run(&["status"]).status.code(), Some(1));
}

#[test]
fn refuses_port_used_by_someone_else() {
    let f = Fake::new("port", "");
    let _other = TcpListener::bind(("127.0.0.1", f.port)).unwrap();
    let out = f.run(&["start", "--no-browser"]);
    assert_eq!(out.status.code(), Some(1));
    assert!(text(&out).contains("already in use outside this background launcher"), "{}", text(&out));
    let stop = f.run(&["stop"]);
    assert!(text(&stop).contains("running outside this launcher"), "{}", text(&stop));
}

#[test]
fn stop_kills_what_ignores_sigterm() {
    let f = Fake::new("stubborn", "ignore-term");
    assert!(f.run(&["start", "--no-browser"]).status.success());
    let worker = f.worker();
    let begin = Instant::now();
    let stop = f.run(&["stop"]);
    assert!(stop.status.success(), "{}", text(&stop));
    assert!(begin.elapsed() >= Duration::from_secs(2), "should wait the stop timeout first");
    assert!(wait_dead(worker));
}

#[test]
fn reports_a_server_that_dies_at_start() {
    let f = Fake::new("crash", "crash");
    let begin = Instant::now();
    let out = f.run(&["start", "--no-browser"]);
    assert_eq!(out.status.code(), Some(1));
    assert!(text(&out).contains("ALAS did not become ready"), "{}", text(&out));
    assert!(begin.elapsed() < Duration::from_secs(10), "should notice the exit, not wait 35 s");
}

#[test]
fn inherited_descriptors_do_not_reach_gui() {
    let f = Fake::new("fds", "");
    // fd 9 open without close-on-exec in the caller, like a harness pipe.
    let cmd = format!("exec 9>/dev/null; exec '{}' --root '{}' --port {} start --no-browser",
                      env!("CARGO_BIN_EXE_alas-supervisor"), f.root.display(), f.port);
    let out = Command::new("sh").arg("-c").arg(cmd).output().unwrap();
    assert!(out.status.success(), "{}", text(&out));
    let fds = std::fs::read_to_string(f.root.join("fds.txt")).unwrap();
    assert!(!fds.split(' ').any(|fd| fd == "9"), "gui.py inherited fd 9: {fds}");
}

#[test]
fn rejects_misplaced_or_bad_options() {
    let bin = env!("CARGO_BIN_EXE_alas-supervisor");
    for args in [&["stop", "--root", "/tmp/x"][..], &["--port", "x", "status"], &["status", "--no-browser"], &["--port"]] {
        let out = Command::new(bin).args(args).output().unwrap();
        assert_eq!(out.status.code(), Some(2), "{args:?}: {}", text(&out));
    }
}

#[test]
fn stale_pidfile_is_ignored() {
    let f = Fake::new("stalepid", "");
    // A pidfile from an old run whose PID now belongs to another process (ourselves).
    let me = std::process::id();
    std::fs::write(f.root.join(".local/alas-background.json"), format!("{{\"pid\": {me}, \"created\": 1.5}}")).unwrap();
    assert!(text(&f.run(&["stop"])).contains("ALAS is already stopped."));
    let out = f.run(&["start", "--no-browser"]);
    assert!(out.status.success(), "{}", text(&out));
    assert!(!text(&out).contains(&format!("(PID {me})")));
}

/// Rust and Python launchers on the same folder (Mac only: needs ALAS's python with psutil).
#[test]
fn works_with_the_python_launcher() {
    let Ok(alas) = std::env::var("ALAS_ROOT") else { return };
    let f = Fake::new("python", "");
    for name in ["alas-background.py", "alas_env.py"] {
        let src = std::fs::read_to_string(Path::new(&alas).join(".local").join(name)).unwrap();
        std::fs::write(f.root.join(".local").join(name), src.replace("22267", &f.port.to_string())).unwrap();
    }
    let py = |action: &str| Command::new(f.root.join(".local/env/bin/python"))
        .arg(f.root.join(".local/alas-background.py")).arg(action).arg("--no-browser")
        .env("PYTHONNOUSERSITE", "1").output().unwrap();
    // Rust starts, Python stops.
    assert!(f.run(&["start", "--no-browser"]).status.success());
    let worker = f.worker();
    let out = py("stop");
    assert!(out.status.success() && text(&out).contains("ALAS stopped."), "{}", text(&out));
    assert!(wait_dead(worker));
    // Python starts, Rust sees it and stops it.
    let out = py("start");
    assert!(out.status.success(), "{}", text(&out));
    let status = f.run(&["status"]);
    assert!(status.status.success(), "{}", text(&status));
    let worker = f.worker();
    let stop = f.run(&["stop"]);
    assert!(stop.status.success() && text(&stop).contains("ALAS stopped."), "{}", text(&stop));
    assert!(wait_dead(worker));
}
