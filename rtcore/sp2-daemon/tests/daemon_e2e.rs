#![cfg(machine = "stewart")]
#![allow(clippy::unwrap_used, clippy::expect_used)]

#[path = "daemon_e2e/config_resend.rs"]
mod config_resend;
#[path = "daemon_e2e/driving.rs"]
mod driving;
#[path = "daemon_e2e/harness.rs"]
mod harness;
#[path = "daemon_e2e/lifecycle.rs"]
mod lifecycle;
#[path = "daemon_e2e/rawlog.rs"]
mod rawlog;
#[path = "daemon_e2e/slow_client.rs"]
mod slow_client;
#[path = "daemon_e2e/stop_owed.rs"]
mod stop_owed;
