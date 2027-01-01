//! The daemon's side of the machine seam (`sp2_core::machine`): what of the machine it reads from a file.

#[cfg(machine = "stewart")]
mod stewart;
#[cfg(machine = "stewart")]
pub use stewart::parse_rig;
#[cfg(all(test, machine = "stewart"))]
pub(crate) use stewart::symmetric_ik;

#[cfg(machine = "gimbal")]
mod gimbal;
#[cfg(machine = "gimbal")]
pub use gimbal::parse_rig;
