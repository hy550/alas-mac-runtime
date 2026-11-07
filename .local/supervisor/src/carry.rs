//! Scheduler carry-over across a restart, as gui.py does it:
//! config/runningalas lists configs whose scheduler was running; copying the
//! names into config/reloadalas makes ProcessManager.restart_processes() start
//! them again. runningalas is only trusted on a watchdog restart; a fresh
//! launch removes it (gui.py clear_running_alas).
use std::io::Write;
use std::path::Path;

pub fn running_names(running: &Path) -> Vec<String> {
    std::fs::read_to_string(running).map(|t| {
        t.lines().map(str::trim).filter(|l| !l.is_empty()).map(str::to_owned).collect()
    }).unwrap_or_default()
}

/// gui.py resume_running_alas(): append runningalas names to reloadalas.
pub fn resume_running(running: &Path, reload: &Path) -> std::io::Result<Vec<String>> {
    let names = running_names(running);
    if !names.is_empty() {
        let mut f = std::fs::OpenOptions::new().create(true).append(true).open(reload)?;
        for name in &names {
            writeln!(f, "{name}")?;
        }
    }
    Ok(names)
}

/// Append names saved earlier (e.g. before a Stop that clears runningalas).
pub fn queue_reload(names: &[String], reload: &Path) -> std::io::Result<()> {
    if names.is_empty() {
        return Ok(());
    }
    let mut f = std::fs::OpenOptions::new().create(true).append(true).open(reload)?;
    for name in names {
        writeln!(f, "{name}")?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn copies_names_and_appends() {
        let dir = std::env::temp_dir().join(format!("sup-carry-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let (running, reload) = (dir.join("runningalas"), dir.join("reloadalas"));
        assert!(resume_running(&running, &reload).unwrap().is_empty());
        assert!(!reload.exists());
        std::fs::write(&running, "alas\n\n  alas2 \n").unwrap();
        std::fs::write(&reload, "old\n").unwrap();
        assert_eq!(resume_running(&running, &reload).unwrap(), vec!["alas", "alas2"]);
        assert_eq!(std::fs::read_to_string(&reload).unwrap(), "old\nalas\nalas2\n");
        queue_reload(&["x".into()], &reload).unwrap();
        assert!(std::fs::read_to_string(&reload).unwrap().ends_with("alas2\nx\n"));
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
