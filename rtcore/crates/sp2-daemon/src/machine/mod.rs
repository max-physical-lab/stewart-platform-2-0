//! The daemon's side of the machine seam (`sp2_core::machine`), from rtcore/machines/<machine>/daemon/ (build.rs), the same names on every
//! machine: its rig file (`parse_rig`), its backlash model (`check_lash`, `build_lash`) and what it keeps on over AUX (`ImuRange`,
//! `write_ask`).

include!(concat!(env!("OUT_DIR"), "/machine.rs"));
