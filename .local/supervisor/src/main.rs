//! alas-supervisor: launcher and watchdog for ALAS on this Mac.
//! Phase 1 has `status` and `env`; start/stop/stale/recover/supervise follow.
use alas_supervisor::{env, layout::{Layout, PORT}, pidfile::PidRecord, procinfo::SystemProbe};
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

const USAGE: &str = "usage: alas-supervisor [--root DIR] <status|env>";

fn port_in_use() -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], PORT));
    TcpStream::connect_timeout(&addr, Duration::from_secs(1)).is_ok()
}

fn status(layout: &Layout) -> i32 {
    let record = PidRecord::read(&layout.pidfile());
    let live = record.filter(|r| r.is_live_gui(&layout.gui(), &SystemProbe));
    match (record, live) {
        (_, Some(r)) => println!("ALAS is running (PID {}).", r.pid),
        (Some(r), None) => println!("Pidfile names PID {}, which is no longer this ALAS.", r.pid),
        (None, None) => println!("No launcher pidfile."),
    }
    println!("Port {PORT}: {}", if port_in_use() { "in use" } else { "free" });
    if live.is_some() { 0 } else { 1 }
}

fn main() {
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    let mut root = None;
    if args.first().map(|a| a == "--root").unwrap_or(false) && args.len() > 1 {
        root = Some(std::path::PathBuf::from(args.remove(1)));
        args.remove(0);
    }
    let layout = match root.map(Layout::new).or_else(|| {
        std::env::current_exe().ok().and_then(|e| Layout::from_exe(&e))
    }) {
        Some(l) => l,
        None => {
            eprintln!("ALAS: cannot find the ALAS folder; pass --root");
            std::process::exit(2);
        }
    };
    let code = match args.first().map(String::as_str) {
        Some("status") => status(&layout),
        Some("env") => {
            let (vars, warning) = env::load_from_disk(&layout.root);
            if let Some(w) = warning {
                eprintln!("{w}");
            }
            for (k, v) in vars {
                println!("{k}={v}");
            }
            0
        }
        _ => {
            eprintln!("{USAGE}");
            2
        }
    };
    std::process::exit(code);
}
