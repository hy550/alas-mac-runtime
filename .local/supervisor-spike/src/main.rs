use std::io::Write;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

/// Same value as psutil.Process(pid).create_time() on macOS:
/// psutil reads proc_pidinfo(PROC_PIDTBSDINFO) and returns
/// pbi_start_tvsec + pbi_start_tvusec / 1000000.0 as a C double.
fn start_time(pid: i32) -> Option<f64> {
    #[cfg(target_os = "macos")]
    unsafe {
        let mut info: libc::proc_bsdinfo = std::mem::zeroed();
        let size = std::mem::size_of::<libc::proc_bsdinfo>() as libc::c_int;
        let n = libc::proc_pidinfo(pid, libc::PROC_PIDTBSDINFO, 0,
                                   &mut info as *mut _ as *mut libc::c_void, size);
        if n != size {
            return None;
        }
        Some(info.pbi_start_tvsec as f64 + info.pbi_start_tvusec as f64 / 1000000.0)
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = pid;
        None
    }
}

const FINDER_QUERY: &str =
    "tell application \"System Events\" to get count of windows of application process \"Finder\"";

fn osascript(script: &str, new_session: bool) -> String {
    let mut cmd = Command::new("/usr/bin/osascript");
    cmd.arg("-e").arg(script).stdin(Stdio::null());
    if new_session {
        // Same detachment as the Python launcher (start_new_session=True).
        unsafe {
            cmd.pre_exec(|| {
                libc::setsid();
                Ok(())
            });
        }
    }
    match cmd.output() {
        Ok(out) => format!("exit={} out={:?} err={:?}", out.status.code().unwrap_or(-1),
                           String::from_utf8_lossy(&out.stdout).trim(),
                           String::from_utf8_lossy(&out.stderr).trim()),
        Err(e) => format!("spawn failed: {e}"),
    }
}

fn main() {
    let root: PathBuf = std::env::args().nth(1).map(PathBuf::from)
        .unwrap_or_else(|| std::env::current_dir().unwrap());
    let python = root.join(".local/env/bin/python");
    let mut failures = 0;

    println!("== 1. Accessibility (System Events) with a Rust parent");
    println!("   rust -> osascript:                      {}", osascript(FINDER_QUERY, false));
    println!("   rust -> new session -> osascript:       {}", osascript(FINDER_QUERY, true));
    let py = format!(
        "import subprocess,sys;r=subprocess.run(['/usr/bin/osascript','-e',sys.argv[1]],capture_output=True,text=True);\
         print('exit=%s out=%r err=%r'%(r.returncode,r.stdout.strip(),r.stderr.strip()))");
    let mut cmd = Command::new(&python);
    cmd.args(["-c", &py, FINDER_QUERY]).env("PYTHONNOUSERSITE", "1").stdin(Stdio::null());
    unsafe {
        cmd.pre_exec(|| {
            libc::setsid();
            Ok(())
        });
    }
    match cmd.output() {
        Ok(out) => println!("   rust -> new session -> python -> osascript (like ALAS): {}",
                            String::from_utf8_lossy(&out.stdout).trim()),
        Err(e) => { println!("   python spawn failed: {e}"); failures += 1; }
    }

    println!("== 2. Process start time vs psutil");
    let mut child = Command::new(&python)
        .args(["-c", "import time; time.sleep(30)"]).stdin(Stdio::null()).spawn()
        .expect("spawn python sleeper");
    let me = std::process::id() as i32;
    let pids = [me, unsafe { libc::getppid() }, child.id() as i32, 1];
    let mut checks = Vec::new();
    for pid in pids {
        match start_time(pid) {
            Some(t) => checks.push((pid, t)),
            None => { println!("   pid {pid}: proc_pidinfo failed"); failures += 1; }
        }
    }
    // Pidfile written by Rust the way Python writes it: {"pid": .., "created": ..}.
    let dir = std::env::temp_dir().join(format!("alas-spike-{me}"));
    std::fs::create_dir_all(&dir).unwrap();
    let pidfile = dir.join("alas-background.json");
    let mut f = std::fs::File::create(&pidfile).unwrap();
    // {:?} on f64 prints the shortest string that round-trips, like Python's repr.
    write!(f, "{{\"pid\": {}, \"created\": {:?}}}", child.id(), start_time(child.id() as i32).unwrap_or(0.0)).unwrap();
    drop(f);
    let pid_list = checks.iter().map(|(p, _)| p.to_string()).collect::<Vec<_>>().join(",");
    let script = format!(
        "import json,psutil,sys\n\
         for pid in [{pid_list}]:\n    print(pid, repr(psutil.Process(pid).create_time()))\n\
         saved=json.load(open(sys.argv[1]))\n\
         print('pidfile', saved['created']==psutil.Process(saved['pid']).create_time())\n\
         json.dump(dict(pid=1,created=psutil.Process(1).create_time()),open(sys.argv[2],'w'))");
    let back = dir.join("from-python.json");
    let out = Command::new(&python).args(["-c", &script]).arg(&pidfile).arg(&back)
        .env("PYTHONNOUSERSITE", "1").output().expect("run python psutil");
    let text = String::from_utf8_lossy(&out.stdout).to_string();
    if !out.status.success() {
        println!("   python failed: {}", String::from_utf8_lossy(&out.stderr));
        failures += 1;
    }
    for (pid, t) in &checks {
        let ps = text.lines().find_map(|l| l.strip_prefix(&format!("{pid} ")))
            .and_then(|v| v.trim().parse::<f64>().ok());
        let same = ps.map(|v| v.to_bits() == t.to_bits()).unwrap_or(false);
        if !same { failures += 1; }
        println!("   pid {pid:>6}: rust {t:?}  psutil {:?}  {}", ps, if same { "SAME" } else { "DIFFERENT" });
    }
    let py_ok = text.lines().any(|l| l.trim() == "pidfile True");
    if !py_ok { failures += 1; }
    println!("   pidfile written by Rust accepted by Python: {}", py_ok);
    let rust_ok = read_created(&back).map(|c| Some(c) == start_time(1)).unwrap_or(false);
    if !rust_ok { failures += 1; }
    println!("   pidfile written by Python accepted by Rust: {}", rust_ok);
    let _ = child.kill();
    let _ = child.wait();
    let _ = std::fs::remove_dir_all(&dir);
    println!("== result: {}", if failures == 0 { "start time OK (check the Accessibility lines above)" } else { "FAILURES" });
    std::process::exit(if failures == 0 { 0 } else { 1 });
}

fn read_created(path: &Path) -> Option<f64> {
    let text = std::fs::read_to_string(path).ok()?;
    let at = text.find("\"created\"")?;
    let rest = text[at + 9..].trim_start().strip_prefix(':')?.trim_start();
    let end = rest.find(|c: char| c == ',' || c == '}').unwrap_or(rest.len());
    rest[..end].trim().parse().ok()
}
