//! .local/alas-background.lock, the same flock() the Python launcher takes, so
//! the two launchers never act at the same time. Python waits forever; we wait
//! up to a timeout so a stuck holder is reported instead of hanging.
use std::fs::{File, OpenOptions};
use std::os::unix::io::AsRawFd;
use std::path::Path;
use std::time::{Duration, Instant};

pub struct LockGuard {
    file: File,
}

impl Drop for LockGuard {
    fn drop(&mut self) {
        unsafe { libc::flock(self.file.as_raw_fd(), libc::LOCK_UN) };
    }
}

#[derive(Debug)]
pub enum LockError {
    Io(std::io::Error),
    TimedOut(Duration),
    Cancelled,
}

impl std::fmt::Display for LockError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            LockError::Io(e) => write!(f, "cannot open the launcher lock: {e}"),
            LockError::TimedOut(d) => write!(f, "another Start/Stop is still running (waited {} s)", d.as_secs()),
            LockError::Cancelled => write!(f, "cancelled while waiting for the launcher lock"),
        }
    }
}

pub fn acquire(path: &Path, timeout: Duration) -> Result<LockGuard, LockError> {
    acquire_while(path, timeout, || true)
}

/// Like acquire, but gives up with Cancelled as soon as keep_going() is false.
pub fn acquire_while(path: &Path, timeout: Duration, keep_going: impl Fn() -> bool) -> Result<LockGuard, LockError> {
    let file = OpenOptions::new().create(true).append(true).open(path).map_err(LockError::Io)?;
    let deadline = Instant::now() + timeout;
    loop {
        if unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } == 0 {
            return Ok(LockGuard { file });
        }
        let err = std::io::Error::last_os_error();
        if err.raw_os_error() != Some(libc::EWOULDBLOCK) {
            return Err(LockError::Io(err));
        }
        if Instant::now() >= deadline {
            return Err(LockError::TimedOut(timeout));
        }
        if !keep_going() {
            return Err(LockError::Cancelled);
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn second_holder_waits_then_gets_it() {
        let dir = std::env::temp_dir().join(format!("sup-lock-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("alas-background.lock");
        let first = acquire(&path, Duration::from_secs(1)).unwrap();
        let start = Instant::now();
        assert!(matches!(acquire(&path, Duration::from_millis(300)), Err(LockError::TimedOut(_))));
        assert!(start.elapsed() >= Duration::from_millis(300));
        assert!(matches!(acquire_while(&path, Duration::from_secs(5), || false), Err(LockError::Cancelled)));
        drop(first);
        assert!(acquire(&path, Duration::from_millis(300)).is_ok());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
