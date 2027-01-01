//! The plate IMU's lines as the ESP32-C3 sends them through the G474's AUX tunnel (`host/sense/imumount.py` `parse`, `parse_cfg`):
//! `imu ax ay az gx gy gz t ts` (seven integer counts and the ESP's clock, 10 us units mod 100 s) and the range answer
//! `ok imu accel=4g gyro=500dps dlpf=3`, and the ESP's own restart (`boot`, `rebooting`), after which the sensor is back at its reset ranges.
//! Any other line is not the IMU's data.

/// One parsed line.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum ImuLine {
    /// A sample: the gyro's counts in the sensor's axes, and the ESP's clock when it was taken (s, mod [`STAMP_WRAP_S`]).
    Sample { gyro: [i16; 3], stamp_s: f64 },
    /// The answer to `imu cfg`: the gyro's full scale (deg/s), which the counts of every later sample are in.
    GyroRange { dps: u32 },
    /// The ESP started again: what `imu cfg` set is gone.
    Restarted,
}

/// The line that sets the ranges the alarm reads the counts at (gyro full scale [`crate::machine::stewart::gyro::GYRO_FULL_SCALE_DPS`]): the daemon asks for
/// it, and the host judges the ESP's answer against the same ranges (`host/sense/imumount.py` `RANGE`; `tests/gyro_constants.rs` holds them equal).
pub const RANGE_COMMAND: &str = "imu cfg 1 1 3";

/// The line that sets the stream's rate (Hz). Not above 200: on REAL with the drives held, 500 and 1000 Hz cost the G474's CAN 1.7 and 4 times
/// the refused sends, and 200 Hz none (bench/results/2026-12-12-imu-rate-ab, #333).
pub const RATE_COMMAND: &str = "imu 200";

/// The ESP's sample clock wraps every 100 s.
pub const STAMP_WRAP_S: f64 = 100.0;

/// Parses one line; `None` when it is not a sample or a range answer.
pub fn parse(text: &str) -> Option<ImuLine> {
    let mut it = text.split_whitespace();
    match it.next()? {
        "imu" => parse_sample(it),
        "ok" => parse_range(it),
        "boot" | "rebooting" => Some(ImuLine::Restarted),
        _ => None,
    }
}

fn parse_sample<'a>(mut it: impl Iterator<Item = &'a str>) -> Option<ImuLine> {
    let mut v = [0i64; 7];
    for slot in &mut v {
        *slot = it.next()?.parse().ok()?;
    }
    let stamp = it.next()?;
    if it.next().is_some() || stamp.len() != 7 || !stamp.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let mut gyro = [0i16; 3];
    for (g, c) in gyro.iter_mut().zip(&v[3..6]) {
        *g = i16::try_from(*c).ok()?;
    }
    Some(ImuLine::Sample {
        gyro,
        stamp_s: stamp.parse::<f64>().ok()? * 1e-5,
    })
}

fn parse_range<'a>(mut it: impl Iterator<Item = &'a str>) -> Option<ImuLine> {
    if it.next()? != "imu" {
        return None;
    }
    it.find_map(|kv| kv.strip_prefix("gyro=")?.strip_suffix("dps")?.parse().ok())
        .map(|dps| ImuLine::GyroRange { dps })
}

#[cfg(all(test, machine = "stewart"))]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    #[test]
    fn a_sample_line_is_its_gyro_counts_and_the_esp_clock() {
        let got = parse("imu 100 -200 8000 -12 34 5 6000 0123456").unwrap();
        assert_eq!(
            got,
            ImuLine::Sample {
                gyro: [-12, 34, 5],
                stamp_s: 1.23456
            }
        );
    }

    #[test]
    fn the_range_answer_names_the_gyro_full_scale() {
        assert_eq!(
            parse("ok imu accel=4g gyro=500dps dlpf=3"),
            Some(ImuLine::GyroRange { dps: 500 })
        );
        assert_eq!(parse("ok imu rate=200"), None);
    }

    #[test]
    fn the_esps_restart_lines_say_its_ranges_are_gone() {
        assert_eq!(parse("boot"), Some(ImuLine::Restarted));
        assert_eq!(parse("rebooting"), Some(ImuLine::Restarted));
        assert_eq!(parse("pong 12"), None);
    }

    #[test]
    fn a_line_that_is_not_a_whole_sample_is_nothing() {
        for bad in [
            "imu 1 2 3 4 5 6 7 012345",
            "imu 1 2 3 4 5 6 7 0123456 9",
            "imu 1 2 3 4 5 x 7 0123456",
            "imu 1 2 3 4 70000 6 7 0123456",
            "ESP,12,3400",
            "",
        ] {
            assert_eq!(parse(bad), None, "{bad:?}");
        }
    }
}
