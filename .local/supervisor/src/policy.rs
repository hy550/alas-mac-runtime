//! Restart back-off, the same rule as gui.py run_with_reload():
//! RESTART_BACKOFF = (10, 30, 60, 120, 300), RESTART_LIMIT = 5, RESTART_WINDOW = 3600.
//! Restarts older than the window are forgotten; with LIMIT restarts inside the
//! window it gives up; otherwise it waits BACKOFF[min(n, last)] seconds, and the
//! restart is recorded when it happens (after the wait).

pub const BACKOFF: [u64; 5] = [10, 30, 60, 120, 300];
pub const LIMIT: usize = 5;
pub const WINDOW: f64 = 3600.0;

#[derive(Debug, PartialEq, Eq)]
pub enum Decision {
    Restart { wait_secs: u64 },
    GiveUp { restarts: usize },
}

#[derive(Debug, Clone, PartialEq)]
pub struct Policy {
    pub backoff: Vec<u64>,
    pub limit: usize,
    pub window: f64,
}

impl Default for Policy {
    fn default() -> Self {
        Policy { backoff: BACKOFF.to_vec(), limit: LIMIT, window: WINDOW }
    }
}

#[derive(Debug, Default, Clone)]
pub struct RestartHistory {
    times: Vec<f64>,
    policy: Policy,
}

impl RestartHistory {
    pub fn with_policy(policy: Policy) -> Self {
        RestartHistory { times: vec![], policy }
    }

    pub fn decide(&mut self, now: f64) -> Decision {
        let window = self.policy.window;
        self.times.retain(|t| now - t < window);
        let n = self.times.len();
        let backoff = &self.policy.backoff;
        if n >= self.policy.limit || backoff.is_empty() {
            Decision::GiveUp { restarts: n }
        } else {
            Decision::Restart { wait_secs: backoff[n.min(backoff.len() - 1)] }
        }
    }

    pub fn record(&mut self, now: f64) {
        self.times.push(now);
    }

    pub fn len(&self) -> usize { self.times.len() }
    pub fn is_empty(&self) -> bool { self.times.is_empty() }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Crash immediately after every restart, like gui.py would see.
    fn crash_loop(gap: f64) -> Vec<Decision> {
        let mut h = RestartHistory::default();
        let mut now = 0.0;
        let mut out = vec![];
        loop {
            let d = h.decide(now);
            match d {
                Decision::Restart { wait_secs } => {
                    now += wait_secs as f64;
                    h.record(now);
                    now += gap;
                    out.push(d);
                }
                Decision::GiveUp { .. } => {
                    out.push(d);
                    return out;
                }
            }
        }
    }

    #[test]
    fn same_sequence_as_gui_py() {
        let waits: Vec<_> = crash_loop(1.0);
        assert_eq!(waits, vec![
            Decision::Restart { wait_secs: 10 }, Decision::Restart { wait_secs: 30 },
            Decision::Restart { wait_secs: 60 }, Decision::Restart { wait_secs: 120 },
            Decision::Restart { wait_secs: 300 }, Decision::GiveUp { restarts: 5 },
        ]);
    }

    #[test]
    fn old_restarts_are_forgotten() {
        let mut h = RestartHistory::default();
        for t in [0.0, 100.0, 200.0, 300.0, 400.0] { h.record(t); }
        assert_eq!(h.decide(3599.0), Decision::GiveUp { restarts: 5 });
        // 0.0 is exactly WINDOW old at 3600: dropped (gui.py keeps only now - t < WINDOW).
        assert_eq!(h.decide(3600.0), Decision::Restart { wait_secs: 300 });
        assert_eq!(h.decide(4401.0), Decision::Restart { wait_secs: 10 });
        assert!(h.is_empty());
    }

    #[test]
    fn crashes_an_hour_apart_never_give_up() {
        let mut h = RestartHistory::default();
        for i in 0..20 {
            let now = i as f64 * 3700.0;
            assert_eq!(h.decide(now), Decision::Restart { wait_secs: 10 });
            h.record(now + 10.0);
        }
    }
}
