//! `alas-supervisor supervise <root>/gui.py`: the watchdog. It is gui.py's
//! parent, restarts it after an unexpected exit with gui.py's own back-off,
//! stops the orphaned scheduler workers first, and resumes the schedulers that
//! were running (config/runningalas -> config/reloadalas), like gui.py
//! run_with_reload() does for its inner web server.
//!
//! Started by `start --supervised`, which holds the launcher lock while we
//! spawn the first gui.py. Every later decision is made under the same lock,
//! so a Stop from either launcher (which holds the lock, kills gui.py and
//! removes the pidfile) is seen as a stop, never undone by a restart.
//! While waiting to restart, the pidfile names the supervisor itself (its
//! command line contains gui.py), so a Stop in that window stops it.
use crate::carry;
use crate::launcher::{self, Config};
use crate::lock;
use crate::pidfile::PidRecord;
use crate::policy::{Decision, RestartHistory};
use crate::procinfo::{ProcEntry, ProcProbe};
use std::io::Write;
use std::process::Child;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

static STOP: AtomicBool = AtomicBool::new(false);

extern "C" fn on_signal(_: libc::c_int) {
    STOP.store(true, Ordering::SeqCst);
}

const LOG_LIMIT: u64 = 1 << 20;

pub fn log(cfg: &Config, message: &str) {
    let path = cfg.layout.supervisor_log();
    if std::fs::metadata(&path).map(|m| m.len() > LOG_LIMIT).unwrap_or(false) {
        let _ = std::fs::rename(&path, path.with_extension("log.1"));
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        let _ = writeln!(f, "{} [{}] {message}", local_time(), std::process::id());
    }
}

fn local_time() -> String {
    unsafe {
        let now = libc::time(std::ptr::null_mut());
        let mut tm: libc::tm = std::mem::zeroed();
        libc::localtime_r(&now, &mut tm);
        let mut buf = [0u8; 32];
        let fmt = b"%Y-%m-%d %H:%M:%S\0";
        let n = libc::strftime(buf.as_mut_ptr() as *mut libc::c_char, buf.len(), fmt.as_ptr() as *const libc::c_char, &tm);
        String::from_utf8_lossy(&buf[..n]).into_owned()
    }
}

fn now_secs() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0)
}

fn sleep_unless_stopped(total: Duration) -> bool {
    let deadline = Instant::now() + total;
    while Instant::now() < deadline {
        if STOP.load(Ordering::SeqCst) {
            return false;
        }
        std::thread::sleep(Duration::from_millis(200).min(deadline - Instant::now()));
    }
    !STOP.load(Ordering::SeqCst)
}

struct Guarded<'a> {
    cfg: &'a Config,
    probe: &'a dyn ProcProbe,
    me: PidRecord,
}

impl Guarded<'_> {
    fn pidfile(&self) -> Option<PidRecord> {
        PidRecord::read(&self.cfg.layout.pidfile())
    }

    /// Remove the pidfile only if it still names `record` (never someone else's).
    fn release_pidfile(&self, record: PidRecord) {
        if self.pidfile() == Some(record) {
            let _ = std::fs::remove_file(self.cfg.layout.pidfile());
        }
    }

    fn finish(&self, code: i32, why: &str) -> i32 {
        self.release_pidfile(self.me);
        if PidRecord::read(&self.cfg.layout.supervisor_file()) == Some(self.me) {
            let _ = std::fs::remove_file(self.cfg.layout.supervisor_file());
        }
        log(self.cfg, &format!("supervisor exits: {why}"));
        code
    }

    /// Stop gui.py and its descendants after SIGTERM/SIGINT to the supervisor.
    fn stop_child(&self, record: PidRecord, child: &mut Child) {
        log(self.cfg, &format!("stopping gui.py PID {}", record.pid));
        if let Err(e) = launcher::terminate_tree(self.cfg, self.probe, record) {
            log(self.cfg, &e);
        }
        let _ = child.wait();
        self.release_pidfile(record);
    }

    fn kill_orphans(&self, orphans: &[ProcEntry]) {
        let alive: Vec<ProcEntry> = orphans.iter()
            .filter(|p| crate::procinfo::same_process_alive(self.probe, p.pid, p.start)).cloned().collect();
        for p in &alive {
            log(self.cfg, &format!("stop orphan process {} ({})", p.pid, p.name));
            unsafe { libc::kill(p.pid, libc::SIGTERM) };
        }
        let left = launcher::kill_remaining(self.probe, &alive, self.cfg.orphan_timeout, self.cfg.kill_timeout);
        for p in left {
            log(self.cfg, &format!("orphan process {} did not exit", p.pid));
        }
    }
}

/// Run until stopped or given up. Returns the exit code.
pub fn run(cfg: &Config, probe: &dyn ProcProbe) -> i32 {
    unsafe {
        libc::signal(libc::SIGTERM, on_signal as extern "C" fn(libc::c_int) as libc::sighandler_t);
        libc::signal(libc::SIGINT, on_signal as extern "C" fn(libc::c_int) as libc::sighandler_t);
        libc::signal(libc::SIGHUP, libc::SIG_IGN);
    }
    let my_pid = std::process::id() as i32;
    let Some(created) = probe.start_time(my_pid) else {
        log(cfg, "cannot read own start time");
        return 1;
    };
    let g = Guarded { cfg, probe, me: PidRecord { pid: my_pid, created } };
    if let Some(other) = launcher::supervisor(cfg, probe).filter(|s| s.pid != my_pid) {
        // `start --supervised` runs us under the lock only after it found ALAS
        // stopped and removed the pidfile. An older supervisor that owns neither
        // the pidfile nor a live gui.py is on its way out (it retires when it
        // gets the lock and sees a pidfile that is not its own): take over.
        if g.pidfile().is_some() || launcher::running(cfg, probe).is_some() {
            log(cfg, &format!("another supervisor (PID {}) is running; exiting", other.pid));
            return 1;
        }
        log(cfg, &format!("supervisor PID {} no longer owns ALAS; taking over", other.pid));
    }
    if let Err(e) = g.me.write(&cfg.layout.supervisor_file()) {
        log(cfg, &format!("cannot write {}: {e}", cfg.layout.supervisor_file().display()));
        return 1;
    }
    let mut history = RestartHistory::with_policy(cfg.policy.clone());

    // A fresh launch: runningalas is only trusted on a watchdog restart (gui.py clear_running_alas).
    let _ = std::fs::remove_file(cfg.layout.running_alas());
    // First gui.py: `start --supervised` holds the lock for us.
    let (mut record, mut child) = match launcher::spawn_server(cfg, probe) {
        Ok(x) => x,
        Err(e) => return g.finish(1, &format!("cannot start gui.py: {e}")),
    };
    log(cfg, &format!("supervising gui.py PID {}", record.pid));

    loop {
        // Watch gui.py, remembering its descendants for the orphan sweep.
        let mut orphans: Vec<ProcEntry> = Vec::new();
        let mut last_scan: Option<Instant> = None;
        let mut reaped_at = f64::MAX;
        let status = loop {
            if STOP.load(Ordering::SeqCst) {
                g.stop_child(record, &mut child);
                return g.finish(0, "stopped by signal");
            }
            match child.try_wait() {
                Ok(Some(status)) => {
                    reaped_at = now_secs();
                    break Some(status);
                }
                Ok(None) => {}
                Err(e) => {
                    log(cfg, &format!("cannot wait for gui.py: {e}"));
                    break None;
                }
            }
            if last_scan.map(|t| t.elapsed() >= Duration::from_secs(2)).unwrap_or(true) {
                let now = probe.descendants(record.pid);
                if !now.is_empty() {
                    orphans = now;
                }
                last_scan = Some(Instant::now());
            }
            std::thread::sleep(Duration::from_millis(500));
        };

        // gui.py is gone (and reaped). Decide under the lock: a Stop in
        // progress holds it and removes the pidfile before letting go.
        let guard = match lock::acquire_while(&cfg.layout.lockfile(), cfg.lock_timeout, || !STOP.load(Ordering::SeqCst)) {
            Ok(guard) => guard,
            Err(e) => {
                g.kill_orphans(&orphans);
                return g.finish(if STOP.load(Ordering::SeqCst) { 0 } else { 1 },
                                &format!("gui.py exited and the lock could not be taken ({e}); not restarting"));
            }
        };
        if STOP.load(Ordering::SeqCst) {
            g.kill_orphans(&orphans);
            g.release_pidfile(record);
            return g.finish(0, "stopped by signal after gui.py exited");
        }
        if g.pidfile() != Some(record) {
            g.kill_orphans(&orphans); // normally none: the Stop already ended them
            return g.finish(0, "gui.py was stopped by a launcher");
        }
        // Workers started after the last scan are still in gui.py's process group.
        // Only processes that started while gui.py lived can belong to it, which
        // rules out a later group that happens to reuse its PID.
        for p in probe.snapshot().into_iter().filter(|p| p.pgid == record.pid && p.pid != record.pid
            && p.start >= record.created && p.start <= reaped_at) {
            if !orphans.iter().any(|o| o.pid == p.pid) {
                orphans.push(p);
            }
        }
        let code = status.map(|s| format!("{s}")).unwrap_or_else(|| "unknown".into());
        // Read before stopping the orphans: the web server's shutdown may rewrite it.
        let names = carry::running_names(&cfg.layout.running_alas());
        if matches!(status, Some(s) if s.success()) {
            // gui.py exits 0 only when asked to stop or when its own watchdog gave up.
            g.kill_orphans(&orphans);
            g.release_pidfile(record);
            drop(guard);
            return g.finish(0, &format!("gui.py PID {} exited normally ({code}); not restarting", record.pid));
        }
        log(cfg, &format!("gui.py PID {} exited unexpectedly ({code})", record.pid));
        g.kill_orphans(&orphans);
        let wait = match history.decide(now_secs()) {
            Decision::GiveUp { restarts } => {
                let _ = std::fs::remove_file(cfg.layout.pidfile());
                drop(guard);
                return g.finish(1, &format!("gui.py restarted {restarts} times within {} s, give up", cfg.policy.window));
            }
            Decision::Restart { wait_secs } => wait_secs,
        };
        // While waiting, the pidfile names us, so Stop ALAS stops us.
        if let Err(e) = g.me.write(&cfg.layout.pidfile()) {
            drop(guard);
            return g.finish(1, &format!("cannot write pidfile: {e}"));
        }
        drop(guard);
        log(cfg, &format!("restart gui.py in {wait} s"));
        if !sleep_unless_stopped(Duration::from_secs(wait)) {
            return g.finish(0, "stopped while waiting to restart");
        }

        let guard = match lock::acquire_while(&cfg.layout.lockfile(), cfg.lock_timeout, || !STOP.load(Ordering::SeqCst)) {
            Ok(guard) => guard,
            Err(e) => return g.finish(if STOP.load(Ordering::SeqCst) { 0 } else { 1 },
                                      &format!("lock not taken before restart ({e}); not restarting")),
        };
        if STOP.load(Ordering::SeqCst) {
            drop(guard);
            return g.finish(0, "stopped while waiting to restart");
        }
        if g.pidfile() != Some(g.me) {
            drop(guard);
            return g.finish(0, "a launcher took over while waiting; not restarting");
        }
        if launcher::port_in_use(cfg.port) {
            drop(guard);
            return g.finish(1, &format!("port {} is in use by something else; not restarting", cfg.port));
        }
        history.record(now_secs());
        let mut resume = names.clone();
        for n in carry::running_names(&cfg.layout.running_alas()) {
            if !resume.contains(&n) {
                resume.push(n);
            }
        }
        match carry::queue_reload(&resume, &cfg.layout.reload_alas()) {
            Ok(()) if !resume.is_empty() => log(cfg, &format!("resume alas after restart: {resume:?}")),
            Ok(()) => {}
            Err(e) => log(cfg, &format!("cannot write reloadalas: {e}")),
        }
        match launcher::spawn_server(cfg, probe) {
            Ok((r, c)) => {
                record = r;
                child = c;
                log(cfg, &format!("supervising gui.py PID {}", record.pid));
            }
            Err(e) => {
                drop(guard);
                return g.finish(1, &format!("cannot restart gui.py: {e}"));
            }
        }
        drop(guard);
    }
}
