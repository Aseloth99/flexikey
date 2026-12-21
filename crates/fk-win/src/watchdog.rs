//! Keeps the keyboard hook alive. Windows silently drops low-level hooks after sleep, RDP or session switches (and
//! when a callback is slow). When the hook has seen no key for 2 minutes while the user is active, a harmless probe
//! key (VK_NONAME) is sent; if the hook does not see it within 800 ms it is retried after 3 s, and after 3 misses in a
//! row the hook is reinstalled. An idle user is never probed.

pub const CHECK_EVERY: f64 = 60.0;
pub const QUIET_BEFORE_PROBE: f64 = 120.0;
pub const ACTIVE_IDLE_MAX: f64 = 30.0;
pub const PROBE_WAIT: f64 = 0.8;
pub const RETRY_AFTER: f64 = 3.0;
pub const MISSES_BEFORE_REINSTALL: u32 = 3;
/// Re-register everything this often anyway.
pub const REFRESH_EVERY: f64 = 600.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Step {
    Nothing,
    SendProbe,
    Reinstall,
}

/// What the watchdog reads each tick.
#[derive(Debug, Clone, Copy)]
pub struct Sample {
    /// Seconds (hook clock).
    pub now: f64,
    /// Seconds of the last event the hook saw.
    pub last_event: f64,
    /// Seconds since any user input (GetLastInputInfo).
    pub idle: f64,
    pub probes_seen: u64,
}

#[derive(Debug, Clone, Default)]
pub struct Watchdog {
    misses: u32,
    next_check: f64,
    pending: Option<(f64, u64, f64)>, // (sent at, probes seen then, last event then)
    pub reinstalls: u32,
}

impl Watchdog {
    pub fn new(now: f64) -> Watchdog {
        Watchdog { next_check: now + CHECK_EVERY, ..Default::default() }
    }

    pub fn misses(&self) -> u32 {
        self.misses
    }

    /// Call often (every few hundred ms).
    pub fn tick(&mut self, s: Sample) -> Step {
        if let Some((sent, seen, last)) = self.pending {
            if s.probes_seen > seen || s.last_event > last {
                // the hook saw the probe (or a real key): healthy
                self.pending = None;
                self.misses = 0;
                self.next_check = s.now + CHECK_EVERY;
                return Step::Nothing;
            }
            if s.now - sent < PROBE_WAIT {
                return Step::Nothing;
            }
            self.pending = None;
            self.misses += 1;
            if self.misses >= MISSES_BEFORE_REINSTALL {
                self.misses = 0;
                self.reinstalls += 1;
                self.next_check = s.now + CHECK_EVERY;
                return Step::Reinstall;
            }
            self.next_check = s.now + RETRY_AFTER;
            return Step::Nothing;
        }
        if s.now < self.next_check {
            return Step::Nothing;
        }
        self.next_check = s.now + CHECK_EVERY;
        let quiet = s.now - s.last_event >= QUIET_BEFORE_PROBE;
        let retrying = self.misses > 0;
        if (quiet || retrying) && s.idle <= ACTIVE_IDLE_MAX {
            self.pending = Some((s.now, s.probes_seen, s.last_event));
            return Step::SendProbe;
        }
        if s.idle > ACTIVE_IDLE_MAX {
            self.misses = 0;
        }
        Step::Nothing
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(now: f64, last_event: f64, idle: f64, probes_seen: u64) -> Sample {
        Sample { now, last_event, idle, probes_seen }
    }

    #[test]
    fn healthy_hook_is_left_alone() {
        let mut w = Watchdog::new(0.0);
        assert_eq!(w.tick(sample(30.0, 29.0, 1.0, 0)), Step::Nothing);
        assert_eq!(w.tick(sample(60.0, 59.0, 1.0, 0)), Step::Nothing); // keys seen recently: no probe
        assert_eq!(w.tick(sample(200.0, 59.0, 1.0, 0)), Step::SendProbe);
        assert_eq!(w.tick(sample(200.3, 200.3, 1.0, 1)), Step::Nothing); // seen
        assert_eq!(w.misses(), 0);
    }

    #[test]
    fn idle_users_are_never_probed() {
        let mut w = Watchdog::new(0.0);
        assert_eq!(w.tick(sample(500.0, 0.0, 400.0, 0)), Step::Nothing);
        assert_eq!(w.tick(sample(600.0, 0.0, 500.0, 0)), Step::Nothing);
    }

    #[test]
    fn three_misses_reinstall() {
        let mut w = Watchdog::new(0.0);
        let mut now = 200.0;
        assert_eq!(w.tick(sample(now, 0.0, 2.0, 0)), Step::SendProbe);
        for miss in 1..=3 {
            now += 0.9;
            let step = w.tick(sample(now, 0.0, 2.0, 0));
            if miss == 3 {
                assert_eq!(step, Step::Reinstall);
                break;
            }
            assert_eq!(step, Step::Nothing);
            assert_eq!(w.misses(), miss);
            now += RETRY_AFTER;
            assert_eq!(w.tick(sample(now, 0.0, 2.0, 0)), Step::SendProbe);
        }
        assert_eq!(w.reinstalls, 1);
        assert_eq!(w.misses(), 0);
    }

    #[test]
    fn a_real_key_between_probes_resets_misses() {
        let mut w = Watchdog::new(0.0);
        assert_eq!(w.tick(sample(200.0, 0.0, 2.0, 0)), Step::SendProbe);
        assert_eq!(w.tick(sample(201.0, 0.0, 2.0, 0)), Step::Nothing);
        assert_eq!(w.misses(), 1);
        assert_eq!(w.tick(sample(204.5, 0.0, 2.0, 0)), Step::SendProbe);
        assert_eq!(w.tick(sample(204.6, 204.55, 2.0, 0)), Step::Nothing); // a real key arrived
        assert_eq!(w.misses(), 0);
    }
}
