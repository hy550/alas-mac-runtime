//! Process facts, read the same way psutil does on macOS.
use std::collections::HashMap;

/// One row of the process table.
#[derive(Debug, Clone, PartialEq)]
pub struct ProcEntry {
    pub pid: i32,
    pub ppid: i32,
    /// Process group: gui.py starts a new session, so its whole tree shares
    /// pgid == gui.py's PID unless a process moves itself out.
    pub pgid: i32,
    pub uid: u32,
    pub name: String,
    pub start: f64,
}

pub trait ProcProbe {
    /// Every process this user can read (psutil.process_iter()).
    fn snapshot(&self) -> Vec<ProcEntry>;
    /// psutil.Process(pid).create_time(); None if the process cannot be read.
    fn start_time(&self, pid: i32) -> Option<f64>;
    /// psutil.Process(pid).cmdline().
    fn cmdline(&self, pid: i32) -> Option<Vec<String>>;
    fn is_zombie(&self, pid: i32) -> bool;

    /// psutil.Process(pid).children(recursive=True), parents before children.
    fn descendants(&self, pid: i32) -> Vec<ProcEntry> {
        descendants_of(&self.snapshot(), pid)
    }
}

pub fn descendants_of(table: &[ProcEntry], pid: i32) -> Vec<ProcEntry> {
    let mut out: Vec<ProcEntry> = Vec::new();
    let mut frontier = vec![pid];
    while let Some(parent) = frontier.pop() {
        for p in table.iter().filter(|p| p.ppid == parent && p.pid != parent) {
            if !out.iter().any(|o| o.pid == p.pid) {
                out.push(p.clone());
                frontier.push(p.pid);
            }
        }
    }
    out
}

/// True while pid exists and is still the process that started at `start`.
pub fn same_process_alive(probe: &dyn ProcProbe, pid: i32, start: f64) -> bool {
    probe.start_time(pid).map(|t| t.to_bits() == start.to_bits()).unwrap_or(false) && !probe.is_zombie(pid)
}

pub struct SystemProbe;

/// Split a KERN_PROCARGS2 buffer: native-endian i32 argc, the executable path,
/// NUL padding, then argc NUL-terminated arguments (environment follows).
pub fn parse_procargs2(buf: &[u8]) -> Option<Vec<String>> {
    if buf.len() < 4 {
        return None;
    }
    let argc = i32::from_ne_bytes([buf[0], buf[1], buf[2], buf[3]]);
    if argc < 0 {
        return None;
    }
    let mut rest = &buf[4..];
    let end = rest.iter().position(|&b| b == 0)?; // executable path
    rest = &rest[end..];
    let start = rest.iter().position(|&b| b != 0)?;
    rest = &rest[start..];
    let mut args = Vec::with_capacity(argc as usize);
    for _ in 0..argc {
        let end = rest.iter().position(|&b| b == 0).unwrap_or(rest.len());
        args.push(String::from_utf8_lossy(&rest[..end]).into_owned());
        if end >= rest.len() {
            break;
        }
        rest = &rest[end + 1..];
    }
    Some(args)
}

#[cfg(target_os = "macos")]
mod imp {
    use super::*;

    fn bsdinfo(pid: i32) -> Option<libc::proc_bsdinfo> {
        unsafe {
            let mut info: libc::proc_bsdinfo = std::mem::zeroed();
            let size = std::mem::size_of::<libc::proc_bsdinfo>() as libc::c_int;
            let n = libc::proc_pidinfo(pid, libc::PROC_PIDTBSDINFO, 0,
                                       &mut info as *mut _ as *mut libc::c_void, size);
            (n == size).then_some(info)
        }
    }

    fn name(info: &libc::proc_bsdinfo) -> String {
        // pbi_name is the long name (empty for some), pbi_comm the 16-char one; psutil prefers the long.
        let pick = |raw: &[libc::c_char]| {
            let bytes: Vec<u8> = raw.iter().take_while(|&&c| c != 0).map(|&c| c as u8).collect();
            String::from_utf8_lossy(&bytes).into_owned()
        };
        let long = pick(&info.pbi_name);
        if long.is_empty() { pick(&info.pbi_comm) } else { long }
    }

    impl ProcProbe for SystemProbe {
        fn snapshot(&self) -> Vec<ProcEntry> {
            let mut pids = vec![0i32; 8192];
            let n = unsafe {
                libc::proc_listallpids(pids.as_mut_ptr() as *mut libc::c_void,
                                       (pids.len() * std::mem::size_of::<i32>()) as libc::c_int)
            };
            if n <= 0 {
                return vec![];
            }
            pids.truncate(n as usize);
            pids.into_iter().filter(|&p| p > 0).filter_map(|pid| {
                bsdinfo(pid).map(|i| ProcEntry {
                    pid,
                    ppid: i.pbi_ppid as i32,
                    pgid: i.pbi_pgid as i32,
                    uid: i.pbi_uid,
                    name: name(&i),
                    start: i.pbi_start_tvsec as f64 + i.pbi_start_tvusec as f64 / 1000000.0,
                })
            }).collect()
        }

        fn start_time(&self, pid: i32) -> Option<f64> {
            // psutil: pbi_start_tvsec + pbi_start_tvusec / 1000000.0 (checked bit-equal in Phase 0).
            bsdinfo(pid).map(|i| i.pbi_start_tvsec as f64 + i.pbi_start_tvusec as f64 / 1000000.0)
        }

        fn cmdline(&self, pid: i32) -> Option<Vec<String>> {
            unsafe {
                let mut argmax: libc::c_int = 0;
                let mut size = std::mem::size_of::<libc::c_int>();
                let mut mib = [libc::CTL_KERN, libc::KERN_ARGMAX];
                if libc::sysctl(mib.as_mut_ptr(), 2, &mut argmax as *mut _ as *mut libc::c_void,
                                &mut size, std::ptr::null_mut(), 0) != 0 {
                    return None;
                }
                let mut buf = vec![0u8; argmax as usize];
                let mut size = buf.len();
                let mut mib = [libc::CTL_KERN, libc::KERN_PROCARGS2, pid];
                if libc::sysctl(mib.as_mut_ptr(), 3, buf.as_mut_ptr() as *mut libc::c_void,
                                &mut size, std::ptr::null_mut(), 0) != 0 {
                    return None;
                }
                parse_procargs2(&buf[..size])
            }
        }

        fn is_zombie(&self, pid: i32) -> bool {
            const SZOMB: u32 = 5;
            bsdinfo(pid).map(|i| i.pbi_status == SZOMB).unwrap_or(false)
        }
    }
}

#[cfg(target_os = "linux")]
mod imp {
    //! Only for running the tests off the Mac.
    use super::*;

    fn stat_fields(pid: i32) -> Option<Vec<String>> {
        let text = std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
        let after = &text[text.rfind(')')? + 2..];
        Some(after.split_whitespace().map(str::to_owned).collect())
    }

    impl ProcProbe for SystemProbe {
        fn snapshot(&self) -> Vec<ProcEntry> {
            let Ok(dir) = std::fs::read_dir("/proc") else { return vec![] };
            dir.filter_map(|e| e.ok()?.file_name().to_str()?.parse::<i32>().ok()).filter_map(|pid| {
                let f = stat_fields(pid)?;
                let text = std::fs::read_to_string(format!("/proc/{pid}/status")).ok()?;
                let uid = text.lines().find_map(|l| l.strip_prefix("Uid:"))?
                    .split_whitespace().nth(1)?.parse().ok()?;
                let name = text.lines().find_map(|l| l.strip_prefix("Name:"))?.trim().to_owned();
                Some(ProcEntry { pid, ppid: f.get(1)?.parse().ok()?, pgid: f.get(2)?.parse().ok()?, uid, name, start: self.start_time(pid)? })
            }).collect()
        }

        fn start_time(&self, pid: i32) -> Option<f64> {
            let ticks: f64 = stat_fields(pid)?.get(19)?.parse().ok()?;
            let btime: f64 = std::fs::read_to_string("/proc/stat").ok()?
                .lines().find_map(|l| l.strip_prefix("btime "))?.trim().parse().ok()?;
            let hz = unsafe { libc::sysconf(libc::_SC_CLK_TCK) } as f64;
            Some(btime + ticks / hz)
        }

        fn cmdline(&self, pid: i32) -> Option<Vec<String>> {
            let raw = std::fs::read(format!("/proc/{pid}/cmdline")).ok()?;
            Some(raw.split(|&b| b == 0).filter(|s| !s.is_empty())
                .map(|s| String::from_utf8_lossy(s).into_owned()).collect())
        }

        fn is_zombie(&self, pid: i32) -> bool {
            stat_fields(pid).and_then(|f| f.first().cloned()).map(|s| s == "Z").unwrap_or(false)
        }
    }
}

/// In-memory processes for tests.
#[derive(Default)]
pub struct FakeProbe {
    procs: HashMap<i32, (f64, Vec<String>, bool)>,
    pub table: Vec<ProcEntry>,
}

impl FakeProbe {
    pub fn add(&mut self, pid: i32, start: f64, args: &[&str], zombie: bool) {
        self.procs.insert(pid, (start, args.iter().map(|s| s.to_string()).collect(), zombie));
    }
}

impl ProcProbe for FakeProbe {
    fn snapshot(&self) -> Vec<ProcEntry> { self.table.clone() }
    fn start_time(&self, pid: i32) -> Option<f64> { self.procs.get(&pid).map(|p| p.0) }
    fn cmdline(&self, pid: i32) -> Option<Vec<String>> { self.procs.get(&pid).map(|p| p.1.clone()) }
    fn is_zombie(&self, pid: i32) -> bool { self.procs.get(&pid).map(|p| p.2).unwrap_or(false) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn procargs2_layout() {
        let mut buf = 3i32.to_ne_bytes().to_vec();
        buf.extend_from_slice(b"/a/python3.8\0\0\0\0python\0-u\0/a/gui.py\0PATH=/bin\0");
        assert_eq!(parse_procargs2(&buf).unwrap(), vec!["python", "-u", "/a/gui.py"]);
        let mut short = 2i32.to_ne_bytes().to_vec();
        short.extend_from_slice(b"/x\0a\0b");
        assert_eq!(parse_procargs2(&short).unwrap(), vec!["a", "b"]);
        assert!(parse_procargs2(&[1, 0]).is_none());
    }

    fn e(pid: i32, ppid: i32) -> ProcEntry {
        ProcEntry { pid, ppid, pgid: 0, uid: 501, name: format!("p{pid}"), start: pid as f64 }
    }

    #[test]
    fn descendants_are_recursive() {
        let table = vec![e(1, 0), e(10, 1), e(11, 10), e(12, 11), e(13, 10), e(20, 1)];
        let pids: Vec<i32> = descendants_of(&table, 10).iter().map(|p| p.pid).collect();
        let mut sorted = pids.clone();
        sorted.sort();
        assert_eq!(sorted, vec![11, 12, 13]);
        assert!(descendants_of(&table, 12).is_empty());
    }

    #[test]
    fn snapshot_has_this_process_and_parent() {
        let me = std::process::id() as i32;
        let table = SystemProbe.snapshot();
        let row = table.iter().find(|p| p.pid == me).expect("self in table");
        assert_eq!(Some(row.start), SystemProbe.start_time(me));
        assert_eq!(row.uid, unsafe { libc::geteuid() });
        assert!(table.iter().any(|p| p.pid == row.ppid));
    }

    #[test]
    fn reads_this_process() {
        let me = std::process::id() as i32;
        let p = SystemProbe;
        let t = p.start_time(me).expect("start time");
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64();
        assert!(t <= now + 1.0 && now - t < 3600.0, "{t} vs {now}");
        let args = p.cmdline(me).expect("cmdline");
        assert!(!args.is_empty());
        assert!(!p.is_zombie(me));
        assert!(p.start_time(i32::MAX - 1).is_none());
    }
}
