//! start / stop / stale / recover / status, behaving like .local/alas-background.py
//! and Recover ALAS.command (same messages, files and timeouts).
use crate::carry;
use crate::env;
use crate::layout::Layout;
use crate::lock;
use crate::pidfile::PidRecord;
use crate::procinfo::{same_process_alive, ProcEntry, ProcProbe, SystemProbe};
use std::fs::OpenOptions;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

#[derive(Clone, Debug)]
pub struct Config {
    pub layout: Layout,
    pub port: u16,
    pub ready_timeout: Duration, // Python: 35 s for HTTP 200
    pub stop_timeout: Duration,  // Python: wait_procs 30 s after SIGTERM
    pub kill_timeout: Duration,  // Python: 5 s after SIGKILL
    pub lock_timeout: Duration,
    pub policy: crate::policy::Policy,
    pub orphan_timeout: Duration, // gui.py STOP_TIMEOUT: 20 s for orphans after a crash
    pub supervisor_exe: Option<std::path::PathBuf>, // default: this executable
}

impl Config {
    pub fn new(layout: Layout) -> Self {
        Config {
            layout,
            port: crate::layout::PORT,
            ready_timeout: Duration::from_secs(35),
            stop_timeout: Duration::from_secs(30),
            kill_timeout: Duration::from_secs(5),
            lock_timeout: Duration::from_secs(120),
            policy: crate::policy::Policy::default(),
            orphan_timeout: Duration::from_secs(20),
            supervisor_exe: None,
        }
    }

    pub fn url(&self) -> String {
        format!("http://127.0.0.1:{}/", self.port)
    }
}

pub type Result<T> = std::result::Result<T, String>;

pub fn log_line(cfg: &Config, message: &str) {
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(cfg.layout.logfile()) {
        let _ = writeln!(f, "{message}");
    }
}

pub fn port_in_use(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, Duration::from_secs(1)).is_ok()
}

/// GET / and check for status 200 (like urllib without proxies).
pub fn http_ok(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut s) = TcpStream::connect_timeout(&addr, Duration::from_secs(1)) else { return false };
    let _ = s.set_read_timeout(Some(Duration::from_secs(1)));
    let _ = s.set_write_timeout(Some(Duration::from_secs(1)));
    if s.write_all(format!("GET / HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n").as_bytes()).is_err() {
        return false;
    }
    let mut buf = [0u8; 32];
    let mut got = 0;
    while got < 12 {
        match s.read(&mut buf[got..]) {
            Ok(0) | Err(_) => break,
            Ok(n) => got += n,
        }
    }
    let head = String::from_utf8_lossy(&buf[..got]);
    head.starts_with("HTTP/1.") && head.get(9..12) == Some("200")
}

/// The gui.py named by the pidfile, if it is still that process.
pub fn running(cfg: &Config, probe: &dyn ProcProbe) -> Option<PidRecord> {
    PidRecord::read(&cfg.layout.pidfile()).filter(|r| r.is_live_gui(&cfg.layout.gui(), probe))
}

pub fn spawn_server(cfg: &Config, probe: &dyn ProcProbe) -> Result<(PidRecord, std::process::Child)> {
    let (loaded, warning) = env::load_from_disk(&cfg.layout.root);
    if let Some(w) = warning {
        log_line(cfg, &w);
    }
    let errors = OpenOptions::new().create(true).append(true).open(cfg.layout.logfile())
        .map_err(|e| format!("cannot open {}: {e}", cfg.layout.logfile().display()))?;
    let mut cmd = Command::new(cfg.layout.python());
    cmd.arg("-u").arg(cfg.layout.gui())
        .args(["--host", "127.0.0.1", "--port", &cfg.port.to_string()])
        .current_dir(&cfg.layout.root)
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(errors);
    // Inherit this process's environment byte for byte (like os.environ.copy()),
    // then apply the configured variables on top.
    env::apply_to(&mut cmd, loaded, std::env::var_os("PYTHONPATH"));
    detach(&mut cmd);
    let mut child = cmd.spawn().map_err(|e| format!("cannot start {}: {e}", cfg.layout.python().display()))?;
    let pid = child.id() as i32;
    let abort = |child: &mut std::process::Child, message: String| {
        // Never leave a gui.py running that no pidfile names.
        let _ = child.kill();
        let _ = child.wait();
        message
    };
    let Some(created) = probe.start_time(pid) else {
        return Err(abort(&mut child, "cannot read the new process start time".into()));
    };
    let record = PidRecord { pid, created };
    if let Err(e) = record.write(&cfg.layout.pidfile()) {
        return Err(abort(&mut child, format!("cannot write pidfile: {e}")));
    }
    Ok((record, child))
}

/// The running `alas-supervisor supervise`, if any (identity checked like the pidfile).
pub fn supervisor(cfg: &Config, probe: &dyn ProcProbe) -> Option<PidRecord> {
    let record = PidRecord::read(&cfg.layout.supervisor_file())?;
    let same = probe.start_time(record.pid).map(|t| t.to_bits() == record.created.to_bits()).unwrap_or(false);
    let ours = probe.cmdline(record.pid).map(|a| a.iter().any(|x| x == "supervise")
        && a.iter().any(|x| *x == cfg.layout.gui().to_string_lossy())).unwrap_or(false);
    (same && ours && !probe.is_zombie(record.pid)).then_some(record)
}

fn spawn_supervisor(cfg: &Config) -> Result<std::process::Child> {
    let exe = match &cfg.supervisor_exe {
        Some(exe) => exe.clone(),
        None => std::env::current_exe().map_err(|e| format!("cannot find alas-supervisor: {e}"))?,
    };
    let errors = OpenOptions::new().create(true).append(true).open(cfg.layout.supervisor_log())
        .map_err(|e| format!("cannot open {}: {e}", cfg.layout.supervisor_log().display()))?;
    let backoff: Vec<String> = cfg.policy.backoff.iter().map(u64::to_string).collect();
    let mut cmd = Command::new(exe);
    cmd.arg("--root").arg(&cfg.layout.root)
        .args(["--port", &cfg.port.to_string()])
        .args(["--stop-timeout", &cfg.stop_timeout.as_secs().to_string()])
        .args(["--backoff", &backoff.join(",")])
        .args(["--restart-limit", &cfg.policy.limit.to_string()])
        // The gui.py path in our own command line lets alas-background.py's
        // running_process() accept the supervisor while it waits to restart.
        .arg("supervise").arg(cfg.layout.gui())
        .current_dir(&cfg.layout.root)
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(errors);
    detach(&mut cmd);
    cmd.spawn().map_err(|e| format!("cannot start the supervisor: {e}"))
}

/// New session (start_new_session=True) and no inherited descriptor above
/// stderr (close_fds=True): mark them close-on-exec, since closing would also
/// close std's exec-error pipe.
pub fn detach(cmd: &mut Command) {
    let max_fd = unsafe { libc::getdtablesize() }.clamp(256, 65536);
    unsafe {
        cmd.pre_exec(move || {
            if libc::setsid() < 0 {
                return Err(std::io::Error::last_os_error());
            }
            for fd in 3..max_fd {
                let flags = libc::fcntl(fd, libc::F_GETFD);
                if flags >= 0 && flags & libc::FD_CLOEXEC == 0 {
                    libc::fcntl(fd, libc::F_SETFD, flags | libc::FD_CLOEXEC);
                }
            }
            Ok(())
        });
    }
}

/// Start (or find) ALAS and wait for its web UI. Caller holds the lock.
/// `supervised` starts it under `alas-supervisor supervise`, which restarts it
/// after a crash; the supervisor spawns gui.py while we still hold the lock.
pub fn start_locked(cfg: &Config, open_browser: bool, probe: &dyn ProcProbe, supervised: bool) -> Result<PidRecord> {
    let current = running(cfg, probe);
    if let (Some(r), Some(s)) = (current, supervisor(cfg, probe)) {
        if r == s {
            // The pidfile names the watchdog: gui.py crashed and is about to be
            // restarted. Return now so we do not hold the lock it needs.
            println!("ALAS exited unexpectedly; its watchdog (PID {}) restarts it shortly.", s.pid);
            println!("Open {} in a minute.", cfg.url());
            return Ok(r);
        }
    }
    let mut child = None;
    if current.is_none() {
        if port_in_use(cfg.port) {
            return Err(format!(
                "Port {} is already in use outside this background launcher. \
                 Stop the old ALAS Terminal session, then run Start ALAS again.", cfg.port));
        }
        if supervised {
            let _ = std::fs::remove_file(cfg.layout.pidfile()); // the supervisor writes a fresh one
            child = Some(spawn_supervisor(cfg)?);
        } else {
            child = Some(spawn_server(cfg, probe)?.1);
        }
    }
    let deadline = Instant::now() + cfg.ready_timeout;
    while Instant::now() < deadline {
        let record = running(cfg, probe);
        let alive = match child.as_mut() {
            Some(c) => matches!(c.try_wait(), Ok(None)),
            None => record.is_some(),
        };
        if !alive {
            break;
        }
        if let Some(record) = record.filter(|_| http_ok(cfg.port)) {
            println!("ALAS is running in the background (PID {}).", record.pid);
            println!("You can close Terminal, Codex, and the browser.");
            println!("Open {} to control it; use Stop ALAS.command to stop it.", cfg.url());
            if open_browser {
                let _ = Command::new("/usr/bin/open").arg(cfg.url()).status();
            }
            return Ok(record);
        }
        std::thread::sleep(Duration::from_millis(500));
    }
    Err(format!("ALAS did not become ready. Check {} and log/.", cfg.layout.logfile().display()))
}

pub fn wait_gone(probe: &dyn ProcProbe, procs: &[ProcEntry], timeout: Duration) -> Vec<ProcEntry> {
    let deadline = Instant::now() + timeout;
    loop {
        let alive: Vec<ProcEntry> = procs.iter()
            .filter(|p| same_process_alive(probe, p.pid, p.start)).cloned().collect();
        if alive.is_empty() || Instant::now() >= deadline {
            return alive;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

/// SIGTERM gui.py (uvicorn's shutdown stops schedulers and workers), wait, then
/// SIGKILL whatever is left of it and its descendants. Caller holds the lock.
pub fn stop_locked(cfg: &Config, probe: &dyn ProcProbe) -> Result<()> {
    let Some(record) = running(cfg, probe) else {
        // gui.py may have just crashed, before the watchdog took the lock to
        // restart it: stop the watchdog too, so this Stop is not undone.
        if let Some(s) = supervisor(cfg, probe) {
            unsafe { libc::kill(s.pid, libc::SIGTERM) };
            let _ = std::fs::remove_file(cfg.layout.pidfile());
            println!("ALAS stopped.");
            return Ok(());
        }
        if port_in_use(cfg.port) {
            return Err("ALAS is running outside this launcher; stop its original Terminal session.".into());
        }
        println!("ALAS is already stopped.");
        return Ok(());
    };
    terminate_tree(cfg, probe, record)?;
    let _ = std::fs::remove_file(cfg.layout.pidfile());
    println!("ALAS stopped.");
    Ok(())
}

pub fn terminate_tree(cfg: &Config, probe: &dyn ProcProbe, record: PidRecord) -> Result<()> {
    let table = probe.snapshot();
    let root = table.iter().find(|p| p.pid == record.pid).cloned().unwrap_or(ProcEntry {
        pid: record.pid, ppid: 0, pgid: 0, uid: 0, name: String::new(), start: record.created,
    });
    let mut procs = vec![root];
    procs.extend(crate::procinfo::descendants_of(&table, record.pid));
    // Also anything left in gui.py's process group (it starts a new session).
    for p in table.iter().filter(|p| p.pgid == record.pid && p.pid != record.pid) {
        if !procs.iter().any(|q| q.pid == p.pid) {
            procs.push(p.clone());
        }
    }
    if same_process_alive(probe, record.pid, record.created) {
        unsafe { libc::kill(record.pid, libc::SIGTERM) };
    }
    if kill_remaining(probe, &procs, cfg.stop_timeout, cfg.kill_timeout).is_empty() {
        Ok(())
    } else {
        Err(format!("ALAS has not finished stopping. Check {}.", cfg.layout.logfile().display()))
    }
}

/// Wait for procs to exit, SIGKILL the rest (re-checking each identity right
/// before the signal), wait again; returns what is still alive.
pub fn kill_remaining(probe: &dyn ProcProbe, procs: &[ProcEntry], grace: Duration, after_kill: Duration) -> Vec<ProcEntry> {
    let alive = wait_gone(probe, procs, grace);
    for p in &alive {
        if same_process_alive(probe, p.pid, p.start) {
            unsafe { libc::kill(p.pid, libc::SIGKILL) };
        }
    }
    wait_gone(probe, &alive, after_kill)
}

/// Start time of this user's newest loginwindow, i.e. the live GUI session.
pub fn login_time(probe: &dyn ProcProbe) -> Option<f64> {
    let me = unsafe { libc::geteuid() };
    probe.snapshot().into_iter()
        .filter(|p| p.name == "loginwindow" && p.uid == me)
        .map(|p| p.start).fold(None, |m, t| Some(m.map_or(t, |m: f64| m.max(t))))
}

/// ALAS started before the current login: it survived a WindowServer crash in
/// the ended session and cannot see the display.
/// A supervisor from the ended session counts too: what it spawns would also
/// be cut off from the display, however new gui.py itself is.
pub fn stale_record(cfg: &Config, probe: &dyn ProcProbe) -> Option<PidRecord> {
    let record = running(cfg, probe)?;
    let login = login_time(probe)?;
    let oldest = supervisor(cfg, probe).map_or(record.created, |s| s.created.min(record.created));
    (oldest < login).then_some(record)
}

/// Recover ALAS.command: if stale, Stop, queue the running schedulers to
/// resume, and Start without a browser. Returns false if nothing was stale.
pub fn recover_locked(cfg: &Config, probe: &dyn ProcProbe) -> Result<bool> {
    let Some(record) = stale_record(cfg, probe) else { return Ok(false) };
    println!("ALAS PID {} predates this login session", record.pid);
    let supervised = supervisor(cfg, probe).is_some();
    let names = carry::running_names(&cfg.layout.running_alas());
    stop_locked(cfg, probe)?;
    carry::queue_reload(&names, &cfg.layout.reload_alas()).map_err(|e| format!("cannot write reloadalas: {e}"))?;
    start_locked(cfg, false, probe, supervised)?;
    Ok(true)
}

pub fn with_lock<T>(cfg: &Config, f: impl FnOnce() -> Result<T>) -> Result<T> {
    let _guard = lock::acquire(&cfg.layout.lockfile(), cfg.lock_timeout).map_err(|e| e.to_string())?;
    f()
}

pub fn system() -> SystemProbe {
    SystemProbe
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::procinfo::FakeProbe;

    fn e(pid: i32, name: &str, uid: u32, start: f64) -> ProcEntry {
        ProcEntry { pid, ppid: 1, pgid: pid, uid, name: name.into(), start }
    }

    #[test]
    fn stale_only_when_alas_predates_login() {
        let dir = std::env::temp_dir().join(format!("sup-stale-{}", std::process::id()));
        std::fs::create_dir_all(dir.join(".local")).unwrap();
        let cfg = Config::new(Layout::new(&dir));
        let gui = cfg.layout.gui().to_string_lossy().into_owned();
        let me = unsafe { libc::geteuid() };
        let mut p = FakeProbe::default();
        p.add(50, 1000.0, &["python", "-u", &gui], false);
        PidRecord { pid: 50, created: 1000.0 }.write(&cfg.layout.pidfile()).unwrap();
        assert!(stale_record(&cfg, &p).is_none()); // no loginwindow
        p.table = vec![e(90, "loginwindow", me, 900.0), e(91, "loginwindow", me + 1, 5000.0)];
        assert!(stale_record(&cfg, &p).is_none()); // ALAS newer than my login; other user ignored
        p.table.push(e(92, "loginwindow", me, 2000.0));
        assert_eq!(stale_record(&cfg, &p).map(|r| r.pid), Some(50));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn http_check_needs_200() {
        use std::net::TcpListener;
        for (reply, ok) in [("HTTP/1.1 200 OK\r\n\r\n", true), ("HTTP/1.1 500 Oops\r\n\r\n", false), ("", false)] {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            let port = listener.local_addr().unwrap().port();
            let t = std::thread::spawn(move || {
                let (mut s, _) = listener.accept().unwrap();
                let mut buf = [0u8; 256];
                let _ = s.read(&mut buf);
                let _ = s.write_all(reply.as_bytes());
            });
            assert_eq!(http_ok(port), ok, "{reply:?}");
            t.join().unwrap();
        }
        assert!(!http_ok(1));
    }
}
