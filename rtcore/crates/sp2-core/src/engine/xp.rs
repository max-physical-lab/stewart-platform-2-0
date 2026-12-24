//! experiment knobs, set by the harness
use std::sync::atomic::{AtomicPtr, Ordering};
#[derive(Clone, Copy)]
pub struct X { pub alin: f64, pub aang: f64, pub glin: f64, pub gang: f64, pub gyaw: f64, pub qdd: f64, pub rho1: bool, pub omega: f64, pub noenv: bool }
static BASE: X = X { alin: 4500.0, aang: 900.0, glin: 0.5, gang: 2.6, gyaw: 2.6, qdd: 3600.0, rho1: false, omega: 135.0, noenv: false };
static CUR: AtomicPtr<X> = AtomicPtr::new(std::ptr::null_mut());
pub fn x() -> &'static X { let p = CUR.load(Ordering::Relaxed); if p.is_null() { &BASE } else { unsafe { &*p } } }
pub fn set(v: X) { CUR.store(Box::into_raw(Box::new(v)), Ordering::Relaxed); }
pub fn base() -> X { BASE }
pub fn amax(i: usize) -> f64 { if i < 3 { x().alin } else { x().aang } }
pub fn gain(i: usize) -> f64 { if i < 3 { x().glin } else if i < 5 { x().gang } else { x().gyaw } }
