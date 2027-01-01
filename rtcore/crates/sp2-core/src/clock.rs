//! Device-to-host clock mapping (`host/clock/model.py ClockModel`).
//!
//! Tracks `theta = device_time - host_time` using two leaky-minimum latencies
//! (`up`: uplink least arrival - dev, `off`: downlink least dev - send).

/// Leaky-minimum NTP-style clock offset tracker (zero heap allocations).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ClockModel {
    pub rise: f64,
    pub rebase: f64,
    pub up: f64,
    pub seen: f64,
    pub now: f64,
    pub theta: f64,
    pub off: f64,
    ping_t: f64,
}

impl ClockModel {
    pub fn new(rise: f64, rebase: f64) -> Self {
        Self {
            rise,
            rebase,
            up: f64::NAN,
            seen: f64::NEG_INFINITY,
            now: f64::NEG_INFINITY,
            theta: 0.0,
            off: f64::NAN,
            ping_t: f64::NEG_INFINITY,
        }
    }

    /// Record a sample stamped `dev` (device s) arriving at host time `t`,
    /// with optional device-reported downlink offset `off`.
    pub fn sample(&mut self, t: f64, dev: f64, off: Option<f64>) -> bool {
        if !t.is_finite() || !dev.is_finite() || dev == self.now {
            return false;
        }
        let d = t - dev;
        if self.up.is_nan() || d > self.up + self.rebase {
            self.up = d;
        } else {
            self.up = (self.up + self.rise * (t - self.seen)).min(d);
        }
        self.seen = t;
        self.now = dev;
        if let Some(o) = off {
            self.off = o;
        }
        self.recompute_theta();
        true
    }

    /// Record a ping sent at `sent`, stamped `dev` on the device, answered at `back`.
    pub fn ping(&mut self, sent: f64, dev: f64, back: f64) -> bool {
        if !sent.is_finite() || !dev.is_finite() || !back.is_finite() || back < sent {
            return false;
        }
        let d = dev - sent;
        if self.off.is_nan() || (d - self.off).abs() > self.rebase {
            self.off = d;
        } else {
            self.off = (self.off + self.rise * (sent - self.ping_t)).min(d);
        }
        self.ping_t = sent;
        let stale = dev > self.now - self.rebase && dev <= self.now;
        if stale || !self.sample(back, dev, None) {
            self.recompute_theta();
        }
        true
    }

    fn recompute_theta(&mut self) {
        if self.off.is_nan() || self.up.is_nan() || (self.off + self.up).abs() > self.rebase {
            self.theta = -self.up;
        } else {
            self.theta = (self.off - self.up) * 0.5;
        }
    }

    /// The fit's θ, or NaN until the first sample was taken: `theta`'s initial 0 is a placeholder for the engine's own
    /// arithmetic, never a measurement, and a reader that maps another clock with it must see unknown instead (#1667).
    pub fn known_theta(&self) -> f64 {
        if self.up.is_finite() {
            self.theta
        } else {
            f64::NAN
        }
    }

    /// Convert host time `t` to device time.
    pub fn local(&self, t: f64) -> f64 {
        t + self.theta
    }

    /// Convert device time `dev` to host time.
    pub fn host(&self, dev: f64) -> f64 {
        dev - self.theta
    }
}

#[cfg(all(test, machine = "stewart"))]
mod tests {
    use super::*;

    #[test]
    fn symmetric_latency_recovers_exact_offset() {
        let mut cm = ClockModel::new(200e-6, 1.0);
        // True theta = +10.0 s (device is 10 s ahead), symmetric 1 ms delay.
        // Device sends dev = 20.000 at host t_tx = 10.000, arrives at t = 10.001 -> d = -9.999.
        // Host sends tag = 10.000, arrives at device dev = 20.001 -> off = +10.001.
        assert!(cm.sample(10.001, 20.0, Some(10.001)));
        assert!((cm.theta - 10.0).abs() < 1e-12);
        assert!((cm.local(10.0) - 20.0).abs() < 1e-12);
        assert!((cm.host(20.0) - 10.0).abs() < 1e-12);
    }

    #[test]
    fn theta_is_unknown_until_the_first_sample() {
        let mut cm = ClockModel::new(200e-6, 1.0);
        assert!(cm.known_theta().is_nan());
        assert!(cm.sample(10.001, 20.0, Some(10.001)));
        assert!((cm.known_theta() - 10.0).abs() < 1e-12);
    }

    #[test]
    fn device_reboot_rebases_uplink() {
        let mut cm = ClockModel::new(200e-6, 1.0);
        assert!(cm.sample(100.0, 50.0, None));
        assert!((cm.theta + 50.0).abs() < 1e-12);
        // Device reboots to 0.1 s at host t = 101.0 -> d = 100.9 > 50.0 + 1.0
        assert!(cm.sample(101.0, 0.1, None));
        assert!((cm.theta + 100.9).abs() < 1e-12);
    }
}
