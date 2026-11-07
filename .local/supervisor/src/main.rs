//! alas-supervisor: launcher and watchdog for ALAS on this Mac.
//!
//!   alas-supervisor start [--no-browser] [--supervised]
//!                                          like Start ALAS.command; --supervised adds the watchdog
//!   alas-supervisor stop                   like Stop ALAS.command
//!   alas-supervisor stale                  exit 0 if ALAS predates this login
//!   alas-supervisor recover                like Recover ALAS.command
//!   alas-supervisor status | env
//!
//!   alas-supervisor supervise <root>/gui.py   the watchdog (started by start --supervised)
//!
//! Testing options (before the command): --root DIR, --port N, --stop-timeout SECS,
//! --backoff 10,30,60 (seconds), --restart-limit N.
use alas_supervisor::{env, launcher::{self, Config}, layout::Layout};
use std::time::Duration;

const USAGE: &str = "usage: alas-supervisor [--root DIR] [--port N] [--stop-timeout S] \
                     [--backoff S,S,..] [--restart-limit N] \
                     <start [--no-browser] [--supervised]|stop|stale|recover|status|env|supervise GUI>";

fn usage() -> ! {
    eprintln!("{USAGE}");
    std::process::exit(2);
}

fn fail(message: &str) -> ! {
    eprintln!("ALAS: {message}");
    std::process::exit(1);
}

fn main() {
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    let (mut root, mut port, mut stop_timeout) = (None, None, None);
    let (mut backoff, mut limit): (Option<Vec<u64>>, Option<usize>) = (None, None);
    while args.first().map(|a| a.starts_with("--")).unwrap_or(false) {
        if args.len() < 2 { usage() }
        let value = args.remove(1);
        match args.remove(0).as_str() {
            "--root" => root = Some(std::path::PathBuf::from(value)),
            "--port" => port = Some(value.parse::<u16>().unwrap_or_else(|_| usage())),
            "--stop-timeout" => stop_timeout = Some(Duration::from_secs(value.parse::<u64>().unwrap_or_else(|_| usage()))),
            "--backoff" => backoff = Some(value.split(',').map(|v| v.trim().parse::<u64>().unwrap_or_else(|_| usage())).collect()),
            "--restart-limit" => limit = Some(value.parse::<usize>().unwrap_or_else(|_| usage())),
            _ => usage(),
        }
    }
    // Anything after the command must be an option of that command, so a
    // misplaced --root/--port can never fall through to the real ALAS.
    let command = args.first().cloned().unwrap_or_default();
    let extra = &args[args.len().min(1)..];
    let ok = match command.as_str() {
        "start" => extra.iter().all(|a| a == "--no-browser" || a == "--supervised"),
        "supervise" => extra.len() == 1,
        _ => extra.is_empty(),
    };
    if !ok {
        usage();
    }
    let root = root.or_else(|| {
        std::env::current_exe().ok().and_then(|e| Layout::from_exe(&e)).map(|l| l.root)
    }).and_then(|r| r.canonicalize().ok()); // gui.py path must match the Python launcher's resolved ROOT
    let Some(root) = root else { fail("cannot find the ALAS folder; pass --root") };
    let mut cfg = Config::new(Layout::new(root));
    if let Some(p) = port { cfg.port = p; }
    if let Some(t) = stop_timeout { cfg.stop_timeout = t; }
    if let Some(b) = backoff { cfg.policy.backoff = b; }
    if let Some(l) = limit { cfg.policy.limit = l; }
    let probe = launcher::system();

    let result: Result<i32, String> = match command.as_str() {
        "start" => launcher::with_lock(&cfg, || {
            launcher::start_locked(&cfg, !extra.iter().any(|a| a == "--no-browser"), &probe,
                                   extra.iter().any(|a| a == "--supervised")).map(|_| 0)
        }),
        "stop" => launcher::with_lock(&cfg, || launcher::stop_locked(&cfg, &probe).map(|_| 0)),
        "stale" => launcher::with_lock(&cfg, || Ok(match launcher::stale_record(&cfg, &probe) {
            Some(r) => { println!("ALAS PID {} predates this login session", r.pid); 0 }
            None => 1,
        })),
        "recover" => launcher::with_lock(&cfg, || launcher::recover_locked(&cfg, &probe).map(|_| 0)),
        "supervise" => {
            if std::path::Path::new(&extra[0]) != cfg.layout.gui() {
                fail(&format!("supervise expects {}", cfg.layout.gui().display()));
            }
            Ok(alas_supervisor::supervise::run(&cfg, &probe))
        }
        "status" => {
            let record = alas_supervisor::pidfile::PidRecord::read(&cfg.layout.pidfile());
            let live = launcher::running(&cfg, &probe);
            match (record, live) {
                (_, Some(r)) => println!("ALAS is running (PID {}).", r.pid),
                (Some(r), None) => println!("Pidfile names PID {}, which is no longer this ALAS.", r.pid),
                (None, None) => println!("No launcher pidfile."),
            }
            if let Some(s) = launcher::supervisor(&cfg, &probe) {
                println!("Watchdog running (PID {}).", s.pid);
            }
            println!("Port {}: {}", cfg.port, if launcher::port_in_use(cfg.port) { "in use" } else { "free" });
            Ok(if live.is_some() { 0 } else { 1 })
        }
        "env" => {
            let (vars, warning) = env::load_from_disk(&cfg.layout.root);
            if let Some(w) = warning { eprintln!("{w}"); }
            for (k, v) in vars { println!("{k}={v}"); }
            Ok(0)
        }
        _ => usage(),
    };
    match result {
        Ok(code) => std::process::exit(code),
        Err(message) => fail(&message),
    }
}
