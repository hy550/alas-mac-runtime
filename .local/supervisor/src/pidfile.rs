//! .local/alas-background.json: {"pid": <int>, "created": <psutil create_time>}.
//! Written by both launchers; a process only counts as ours if its start time
//! equals "created" exactly and its command line has <root>/gui.py, as in
//! alas-background.py running_process().
use crate::procinfo::ProcProbe;
use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PidRecord {
    pub pid: i32,
    pub created: f64,
}

impl PidRecord {
    pub fn parse(text: &str) -> Option<PidRecord> {
        let v: serde_json::Value = serde_json::from_str(text).ok()?;
        let pid = v.get("pid")?.as_i64()?;
        let created = v.get("created")?.as_f64()?;
        if pid <= 0 || pid > i32::MAX as i64 {
            return None;
        }
        Some(PidRecord { pid: pid as i32, created })
    }

    /// Same text as Python's json.dumps({"pid": pid, "created": created}).
    /// Rust's {:?} for f64 is the shortest round-trip form, like Python's repr.
    pub fn to_json(&self) -> String {
        format!("{{\"pid\": {}, \"created\": {:?}}}", self.pid, self.created)
    }

    pub fn read(path: &Path) -> Option<PidRecord> {
        PidRecord::parse(&std::fs::read_to_string(path).ok()?)
    }

    /// Write via a temporary file and rename, so a reader never sees half a file.
    pub fn write(&self, path: &Path) -> std::io::Result<()> {
        let tmp = path.with_extension("json.tmp");
        std::fs::write(&tmp, self.to_json())?;
        std::fs::rename(&tmp, path)
    }

    /// True if pid is still the gui.py this record was written for.
    pub fn is_live_gui(&self, gui: &Path, probe: &dyn ProcProbe) -> bool {
        let gui = gui.to_string_lossy();
        probe.start_time(self.pid).map(|t| t.to_bits() == self.created.to_bits()).unwrap_or(false)
            && probe.cmdline(self.pid).map(|args| args.iter().any(|a| *a == gui)).unwrap_or(false)
            && !probe.is_zombie(self.pid)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::procinfo::FakeProbe;

    #[test]
    fn parses_python_output() {
        let r = PidRecord::parse("{\"pid\": 56545, \"created\": 1794045067.07346}").unwrap();
        assert_eq!(r, PidRecord { pid: 56545, created: 1794045067.07346 });
        assert_eq!(r.to_json(), "{\"pid\": 56545, \"created\": 1794045067.07346}");
        for bad in ["", "{}", "[1]", "{\"pid\": -1, \"created\": 1.0}", "{\"pid\": 3}", "{\"pid\": \"3\", \"created\": 1}"] {
            assert!(PidRecord::parse(bad).is_none(), "{bad}");
        }
        // Integral float: Python writes 5.0, so must we.
        assert_eq!(PidRecord { pid: 1, created: 5.0 }.to_json(), "{\"pid\": 1, \"created\": 5.0}");
    }

    #[test]
    fn round_trips_exactly() {
        for x in [1794045351.548087, 1794045343.171673, 0.1 + 0.2, 1e9 + 1.0 / 3.0] {
            let r = PidRecord { pid: 7, created: x };
            assert_eq!(PidRecord::parse(&r.to_json()).unwrap().created.to_bits(), x.to_bits());
        }
    }

    #[test]
    fn identity_needs_time_cmdline_and_not_zombie() {
        let gui = Path::new("/a/alas/gui.py");
        let mut p = FakeProbe::default();
        p.add(10, 100.5, &["/a/alas/.local/env/bin/python", "-u", "/a/alas/gui.py", "--port", "22267"], false);
        let rec = PidRecord { pid: 10, created: 100.5 };
        assert!(rec.is_live_gui(gui, &p));
        assert!(!PidRecord { pid: 10, created: 100.50000001 }.is_live_gui(gui, &p)); // reused pid
        assert!(!PidRecord { pid: 11, created: 100.5 }.is_live_gui(gui, &p)); // gone
        assert!(!rec.is_live_gui(Path::new("/b/alas/gui.py"), &p)); // another checkout
        p.add(10, 100.5, &["python", "/a/alas/gui.py"], true);
        assert!(!rec.is_live_gui(gui, &p)); // zombie
    }

    #[test]
    fn write_then_read() {
        let dir = std::env::temp_dir().join(format!("sup-pid-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("alas-background.json");
        let rec = PidRecord { pid: 42, created: 1794045067.07346 };
        rec.write(&path).unwrap();
        assert_eq!(PidRecord::read(&path), Some(rec));
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
