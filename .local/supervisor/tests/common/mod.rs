//! Shared fake ALAS for the end-to-end tests.
#![allow(dead_code)]
use std::process::{Command, Output};
use std::time::{Duration, Instant};
use std::net::TcpListener;
use std::path::{Path, PathBuf};

pub const FAKE_GUI: &str = r#"
import http.server, os, signal, subprocess, sys, threading, time
port = int(sys.argv[sys.argv.index('--port') + 1])
mode = open('fake_mode').read().strip() if os.path.exists('fake_mode') else ''
if mode == 'crash':
    sys.exit(3)
if mode == 'ignore-term':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if mode == 'crash-later':
    threading.Timer(1.5, lambda: os._exit(1)).start()
if mode == 'exit0-later':
    threading.Timer(1.5, lambda: os._exit(0)).start()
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

pub fn real_python() -> PathBuf {
    if let Ok(root) = std::env::var("ALAS_ROOT") {
        return Path::new(&root).join(".local/env/bin/python");
    }
    let out = Command::new("sh").args(["-c", "command -v python3"]).output().unwrap();
    PathBuf::from(String::from_utf8(out.stdout).unwrap().trim())
}

/// Ports below the ephemeral range, never handed out twice in one test binary,
/// so a port cannot be taken by another test's outgoing connection meanwhile.
pub fn free_port() -> u16 {
    use std::sync::atomic::{AtomicU16, Ordering};
    static NEXT: AtomicU16 = AtomicU16::new(0);
    let base = 20000 + (std::process::id() % 80) as u16 * 150;
    loop {
        let port = base + NEXT.fetch_add(1, Ordering::Relaxed) % 150;
        // Binding 127.0.0.1 can succeed while another app listens on [::] or
        // 0.0.0.0 with the same port (seen on the Mac), so also require that
        // nothing answers there.
        if TcpListener::bind(("127.0.0.1", port)).is_ok() && !alas_supervisor::launcher::port_in_use(port) {
            return port;
        }
    }
}

pub struct Fake {
    pub root: PathBuf,
    pub port: u16,
}

impl Fake {
    pub fn new(name: &str, mode: &str) -> Fake {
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

    pub fn run(&self, args: &[&str]) -> Output {
        self.run_with(&[], args)
    }

    pub fn run_with(&self, flags: &[&str], args: &[&str]) -> Output {
        let port = self.port.to_string();
        let root = self.root.to_string_lossy().into_owned();
        let mut all = vec!["--root", &root, "--port", &port, "--stop-timeout", "2"];
        all.extend_from_slice(flags);
        all.extend_from_slice(args);
        Command::new(env!("CARGO_BIN_EXE_alas-supervisor")).args(&all).output().unwrap()
    }

    pub fn worker(&self) -> i32 {
        std::fs::read_to_string(self.root.join("worker.pid")).unwrap().trim().parse().unwrap()
    }
}

impl Drop for Fake {
    fn drop(&mut self) {
        let _ = self.run(&["stop"]);
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

pub fn text(o: &Output) -> String {
    format!("{}{}", String::from_utf8_lossy(&o.stdout), String::from_utf8_lossy(&o.stderr))
}

pub fn alive(pid: i32) -> bool {
    // A zombie (exited, not yet reaped) counts as gone.
    use alas_supervisor::procinfo::{ProcProbe, SystemProbe};
    SystemProbe.start_time(pid).is_some() && !SystemProbe.is_zombie(pid)
}

pub fn wait_dead(pid: i32) -> bool {
    wait_until(Duration::from_secs(5), || !alive(pid))
}

pub fn wait_until(limit: Duration, mut done: impl FnMut() -> bool) -> bool {
    let deadline = Instant::now() + limit;
    while Instant::now() < deadline {
        if done() { return true; }
        std::thread::sleep(Duration::from_millis(50));
    }
    done()
}


