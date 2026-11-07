//! The watchdog (`start --supervised`) against a fake gui.py on a spare port.
mod common;
use alas_supervisor::pidfile::PidRecord;
use common::*;
use std::path::Path;
use std::process::Command;
use std::time::Duration;

const FAST: [&str; 4] = ["--backoff", "1", "--restart-limit", "3"];

fn pidfile(f: &Fake) -> Option<PidRecord> {
    PidRecord::read(&f.root.join(".local/alas-background.json"))
}

fn supervisor(f: &Fake) -> Option<PidRecord> {
    PidRecord::read(&f.root.join(".local/alas-supervisor.json"))
}

fn sup_log(f: &Fake) -> String {
    std::fs::read_to_string(f.root.join(".local/alas-supervisor.log")).unwrap_or_default()
}

fn start(f: &Fake, flags: &[&str]) -> (PidRecord, PidRecord) {
    let out = f.run_with(flags, &["start", "--no-browser", "--supervised"]);
    assert!(out.status.success(), "{}\n{}", text(&out), sup_log(f));
    let gui = pidfile(f).expect("pidfile");
    let sup = supervisor(f).expect("supervisor file");
    assert_ne!(gui.pid, sup.pid);
    assert!(text(&out).contains(&format!("(PID {})", gui.pid)), "{}", text(&out));
    (gui, sup)
}

#[test]
fn restarts_after_a_crash_and_resumes_schedulers() {
    let f = Fake::new("sup-crash", "");
    let (gui, sup) = start(&f, &FAST);
    let worker = f.worker();
    std::fs::write(f.root.join("config/runningalas"), "alas\n").unwrap();
    unsafe { libc::kill(gui.pid, libc::SIGKILL) };
    assert!(wait_until(Duration::from_secs(15), || pidfile(&f).map(|r| r.pid != gui.pid && r.pid != sup.pid && alive(r.pid)).unwrap_or(false)
        && alas_supervisor::launcher::http_ok(f.port)), "no restart:\n{}", sup_log(&f));
    assert!(wait_dead(worker), "orphan worker {worker} survived");
    assert_eq!(std::fs::read_to_string(f.root.join("config/reloadalas")).unwrap(), "alas\n");
    let log = sup_log(&f);
    assert!(log.contains("exited unexpectedly") && log.contains("restart gui.py in 1 s") && log.contains("stop orphan process"), "{log}");
    let status = f.run(&["status"]);
    assert!(text(&status).contains(&format!("Watchdog running (PID {})", sup.pid)), "{}", text(&status));

    // A normal Stop stops everything and is not undone.
    let new_gui = pidfile(&f).unwrap();
    let new_worker = f.worker();
    let stop = f.run(&["stop"]);
    assert!(stop.status.success() && text(&stop).contains("ALAS stopped."), "{}", text(&stop));
    assert!(wait_dead(new_gui.pid) && wait_dead(new_worker) && wait_dead(sup.pid), "{}", sup_log(&f));
    std::thread::sleep(Duration::from_secs(2));
    assert!(!alas_supervisor::launcher::port_in_use(f.port), "restarted after Stop:\n{}", sup_log(&f));
    assert!(pidfile(&f).is_none() && supervisor(&f).is_none());
    assert!(sup_log(&f).contains("stopped by a launcher"));
}

#[test]
fn stop_while_waiting_to_restart() {
    let f = Fake::new("sup-wait", "");
    let (gui, sup) = start(&f, &["--backoff", "4"]);
    unsafe { libc::kill(gui.pid, libc::SIGKILL) };
    assert!(wait_until(Duration::from_secs(5), || pidfile(&f) == Some(sup)), "pidfile should name the supervisor:\n{}", sup_log(&f));
    let stop = f.run(&["stop"]);
    assert!(stop.status.success() && text(&stop).contains("ALAS stopped."), "{}", text(&stop));
    assert!(wait_dead(sup.pid));
    std::thread::sleep(Duration::from_secs(5));
    assert!(!alas_supervisor::launcher::port_in_use(f.port), "restarted after Stop:\n{}", sup_log(&f));
    assert!(sup_log(&f).contains("stopped while waiting to restart"));
}

#[test]
fn gives_up_after_the_restart_limit() {
    let f = Fake::new("sup-giveup", "crash-later");
    let (_, sup) = start(&f, &["--backoff", "1", "--restart-limit", "2"]);
    assert!(wait_until(Duration::from_secs(25), || !alive(sup.pid)), "supervisor still running:\n{}", sup_log(&f));
    let log = sup_log(&f);
    assert_eq!(log.matches("exited unexpectedly").count(), 3, "{log}");
    assert!(log.contains("restarted 2 times within"), "{log}");
    assert!(pidfile(&f).is_none() && supervisor(&f).is_none());
}

#[test]
fn sigterm_to_the_supervisor_stops_alas() {
    let f = Fake::new("sup-term", "");
    let (gui, sup) = start(&f, &FAST);
    let worker = f.worker();
    unsafe { libc::kill(sup.pid, libc::SIGTERM) };
    assert!(wait_dead(sup.pid) && wait_dead(gui.pid) && wait_dead(worker), "{}", sup_log(&f));
    assert!(pidfile(&f).is_none() && supervisor(&f).is_none());
}

#[test]
fn second_supervised_start_finds_the_running_one() {
    let f = Fake::new("sup-twice", "");
    let (gui, sup) = start(&f, &FAST);
    let (gui2, sup2) = start(&f, &FAST);
    assert_eq!((gui, sup), (gui2, sup2));
}

#[test]
fn stop_then_supervised_start_right_away() {
    let f = Fake::new("sup-restart", "");
    let (_, sup) = start(&f, &FAST);
    for _ in 0..3 {
        assert!(f.run(&["stop"]).status.success());
        let (gui2, sup2) = start(&f, &FAST);
        assert_ne!(sup2.pid, sup.pid);
        assert!(alive(gui2.pid) && alive(sup2.pid), "{}", sup_log(&f));
    }
    assert!(wait_dead(sup.pid), "old supervisor should retire:\n{}", sup_log(&f));
    let (gui, sup) = (pidfile(&f).unwrap(), supervisor(&f).unwrap());
    std::thread::sleep(Duration::from_secs(1));
    assert_eq!((pidfile(&f), supervisor(&f)), (Some(gui), Some(sup)), "{}", sup_log(&f));
}

#[test]
fn start_during_backoff_returns_at_once() {
    let f = Fake::new("sup-startwait", "");
    let (gui, sup) = start(&f, &["--backoff", "3"]);
    unsafe { libc::kill(gui.pid, libc::SIGKILL) };
    assert!(wait_until(Duration::from_secs(5), || pidfile(&f) == Some(sup)));
    let begin = std::time::Instant::now();
    let out = f.run(&["start", "--no-browser", "--supervised"]);
    assert!(out.status.success() && text(&out).contains("restarts it shortly"), "{}", text(&out));
    assert!(begin.elapsed() < Duration::from_secs(2));
    assert!(wait_until(Duration::from_secs(10), || pidfile(&f).map(|r| r.pid != sup.pid && r.pid != gui.pid).unwrap_or(false)
        && alas_supervisor::launcher::http_ok(f.port)), "{}", sup_log(&f));
}

#[test]
fn clean_exit_is_not_restarted() {
    let f = Fake::new("sup-clean", "exit0-later");
    let (_, sup) = start(&f, &FAST);
    assert!(wait_until(Duration::from_secs(10), || !alive(sup.pid)), "{}", sup_log(&f));
    assert!(sup_log(&f).contains("exited normally"), "{}", sup_log(&f));
    assert!(!sup_log(&f).contains("restart gui.py in"));
    assert!(pidfile(&f).is_none() && supervisor(&f).is_none());
}

#[test]
fn fresh_start_clears_runningalas() {
    let f = Fake::new("sup-fresh", "");
    std::fs::write(f.root.join("config/runningalas"), "stale\n").unwrap();
    start(&f, &FAST);
    assert!(!f.root.join("config/runningalas").exists());
}

/// The system, but with a login session that started now (after ALAS).
struct NewLogin(f64);

impl alas_supervisor::procinfo::ProcProbe for NewLogin {
    fn snapshot(&self) -> Vec<alas_supervisor::procinfo::ProcEntry> {
        let mut t = alas_supervisor::procinfo::SystemProbe.snapshot();
        t.push(alas_supervisor::procinfo::ProcEntry { pid: 999_999, ppid: 1, pgid: 999_999,
            uid: unsafe { libc::geteuid() }, name: "loginwindow".into(), start: self.0 });
        t
    }
    fn start_time(&self, pid: i32) -> Option<f64> { alas_supervisor::procinfo::SystemProbe.start_time(pid) }
    fn cmdline(&self, pid: i32) -> Option<Vec<String>> { alas_supervisor::procinfo::SystemProbe.cmdline(pid) }
    fn is_zombie(&self, pid: i32) -> bool { alas_supervisor::procinfo::SystemProbe.is_zombie(pid) }
}

#[test]
fn recover_replaces_a_supervised_alas_from_an_old_session() {
    use alas_supervisor::launcher::{self, Config};
    let f = Fake::new("sup-recover", "");
    let (gui, sup) = start(&f, &FAST);
    std::fs::write(f.root.join("config/runningalas"), "alas\n").unwrap();
    let mut cfg = Config::new(alas_supervisor::layout::Layout::new(&f.root));
    cfg.port = f.port;
    cfg.stop_timeout = Duration::from_secs(2);
    cfg.policy.backoff = vec![1];
    cfg.policy.limit = 3;
    cfg.supervisor_exe = Some(env!("CARGO_BIN_EXE_alas-supervisor").into());
    let login = NewLogin(std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64() + 1.0);
    assert!(launcher::stale_record(&cfg, &login).is_some());
    let done = launcher::with_lock(&cfg, || launcher::recover_locked(&cfg, &login));
    assert_eq!(done, Ok(true), "{}", sup_log(&f));
    let (gui2, sup2) = (pidfile(&f).unwrap(), supervisor(&f).unwrap());
    assert!(gui2.pid != gui.pid && sup2.pid != sup.pid && alive(gui2.pid) && alive(sup2.pid), "{}", sup_log(&f));
    assert!(wait_dead(sup.pid), "old supervisor should retire:\n{}", sup_log(&f));
    assert_eq!(std::fs::read_to_string(f.root.join("config/reloadalas")).unwrap(), "alas\n");
    std::thread::sleep(Duration::from_secs(1));
    assert_eq!(supervisor(&f), Some(sup2));
}

/// Python's Stop ALAS must stop a supervised ALAS for good (Mac only).
#[test]
fn python_stop_is_never_undone() {
    let Ok(alas) = std::env::var("ALAS_ROOT") else { return };
    let f = Fake::new("sup-python", "");
    for name in ["alas-background.py", "alas_env.py"] {
        let src = std::fs::read_to_string(Path::new(&alas).join(".local").join(name)).unwrap();
        std::fs::write(f.root.join(".local").join(name), src.replace("22267", &f.port.to_string())).unwrap();
    }
    let py_stop = || Command::new(f.root.join(".local/env/bin/python"))
        .arg(f.root.join(".local/alas-background.py")).arg("stop")
        .env("PYTHONNOUSERSITE", "1").output().unwrap();
    // While gui.py runs.
    let (gui, sup) = start(&f, &FAST);
    let out = py_stop();
    assert!(out.status.success() && text(&out).contains("ALAS stopped."), "{}", text(&out));
    assert!(wait_dead(gui.pid) && wait_dead(sup.pid), "{}", sup_log(&f));
    std::thread::sleep(Duration::from_secs(3));
    assert!(!alas_supervisor::launcher::port_in_use(f.port), "{}", sup_log(&f));
    // While the supervisor waits to restart.
    let (gui, sup) = start(&f, &["--backoff", "4"]);
    unsafe { libc::kill(gui.pid, libc::SIGKILL) };
    assert!(wait_until(Duration::from_secs(5), || pidfile(&f) == Some(sup)));
    let out = py_stop();
    assert!(out.status.success() && text(&out).contains("ALAS stopped."), "{}", text(&out));
    assert!(wait_dead(sup.pid));
    std::thread::sleep(Duration::from_secs(5));
    assert!(!alas_supervisor::launcher::port_in_use(f.port), "{}", sup_log(&f));
}
