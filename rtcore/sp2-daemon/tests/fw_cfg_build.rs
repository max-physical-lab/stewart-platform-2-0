#![allow(dead_code)]

//! build.rs's parser tests (`#[cfg(test)]` at its foot): `cargo test` never builds a build
//! script as a test crate, so including it here is what runs them.

mod build_rs {
    include!("../../hwc/core/build.rs");
}
