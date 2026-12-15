//! Python bindings (`sp2_core`) exposing `sp2-core` via PyO3 so offline
//! simulation, evaluation, and the live Rust daemon run one implementation.

use pyo3::create_exception;
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

create_exception!(sp2_core, GuardTripError, PyRuntimeError);

use sp2_core::LEGS;
use sp2_core::clock::ClockModel;
use sp2_core::kin::{CrankIK, DEFAULT_FK_ITERS, DEFAULT_FK_TOL, LegGeom};
use sp2_core::safety::{AccelGuard, SourceLabel, SourceSwitch, ramp, settle};
use sp2_core::wire::{cobs_decode, cobs_encode, crc16, crc32};

#[pyfunction]
fn version_info() -> (usize, f64, u16) {
    (
        sp2_core::LEGS,
        sp2_core::HOST_HZ,
        sp2_core::IPC_PROTOCOL_VERSION,
    )
}

#[pyfunction(name = "crc16")]
fn py_crc16(data: &[u8]) -> u16 {
    crc16(data)
}

#[pyfunction(name = "crc32")]
fn py_crc32(data: &[u8]) -> u32 {
    crc32(data)
}

#[pyfunction(name = "cobs_encode")]
fn py_cobs_encode<'py>(py: Python<'py>, data: &[u8]) -> Bound<'py, PyBytes> {
    PyBytes::new(py, &cobs_encode(data))
}

#[pyfunction(name = "cobs_decode")]
fn py_cobs_decode<'py>(py: Python<'py>, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    let out = cobs_decode(data).map_err(|e| PyValueError::new_err(e.0))?;
    Ok(PyBytes::new(py, &out))
}

#[pyclass(name = "ClockModel")]
struct PyClockModel {
    inner: ClockModel,
}

#[pymethods]
impl PyClockModel {
    #[new]
    fn new(rise: f64, rebase: f64) -> Self {
        Self {
            inner: ClockModel::new(rise, rebase),
        }
    }

    #[pyo3(signature = (t, dev, off=None))]
    fn sample(&mut self, t: f64, dev: f64, off: Option<f64>) -> bool {
        self.inner.sample(t, dev, off)
    }

    fn ping(&mut self, sent: f64, dev: f64, back: f64) -> bool {
        self.inner.ping(sent, dev, back)
    }

    fn local(&self, t: f64) -> f64 {
        self.inner.local(t)
    }

    fn host(&self, dev: f64) -> f64 {
        self.inner.host(dev)
    }

    #[getter]
    fn theta(&self) -> f64 {
        self.inner.theta
    }

    #[getter]
    fn up(&self) -> f64 {
        self.inner.up
    }

    #[getter]
    fn off(&self) -> f64 {
        self.inner.off
    }
}

#[pyclass(name = "CrankIK")]
struct PyCrankIK {
    inner: CrankIK,
}

type LegTuple = ([f64; 3], [f64; 3], [f64; 3], [f64; 3], [f64; 3], f64, f64);

#[pymethods]
impl PyCrankIK {
    #[new]
    fn new(center: [f64; 3], legs: Vec<LegTuple>) -> PyResult<Self> {
        if legs.len() != LEGS {
            return Err(PyValueError::new_err("CrankIK requires 6 legs"));
        }
        let arr: [LegGeom; LEGS] = core::array::from_fn(|i| {
            let (upper, pivot, e1, e2, w, c, rod) = legs[i];
            LegGeom {
                upper,
                pivot,
                e1,
                e2,
                w,
                c,
                rod,
            }
        });
        Ok(Self {
            inner: CrankIK::new(center, arr),
        })
    }

    #[pyo3(signature = (pose, prev=None, branch=None))]
    fn reach(
        &self,
        pose: [f64; LEGS],
        prev: Option<[f64; LEGS]>,
        branch: Option<[u8; LEGS]>,
    ) -> ([f64; LEGS], [bool; LEGS]) {
        self.inner.reach(&pose, prev.as_ref(), branch.as_ref())
    }

    #[pyo3(signature = (pose, branch=None))]
    fn jacobian(
        &self,
        pose: [f64; LEGS],
        branch: Option<[u8; LEGS]>,
    ) -> PyResult<[[f64; LEGS]; LEGS]> {
        self.inner
            .jacobian(&pose, branch.as_ref())
            .ok_or_else(|| PyValueError::new_err("pose out of reach or singular"))
    }

    #[pyo3(signature = (q, guess, tol=DEFAULT_FK_TOL, iters=DEFAULT_FK_ITERS))]
    fn forward(
        &self,
        q: [f64; LEGS],
        guess: [f64; LEGS],
        tol: f64,
        iters: usize,
    ) -> PyResult<[f64; LEGS]> {
        self.inner
            .forward(&q, &guess, tol, iters)
            .map_err(|e| PyValueError::new_err(e.0))
    }

    #[getter]
    fn branch(&self) -> [u8; LEGS] {
        self.inner.branch
    }
}

#[pyclass(name = "AccelGuard")]
struct PyAccelGuard {
    inner: AccelGuard,
}

#[pymethods]
impl PyAccelGuard {
    #[new]
    fn new() -> Self {
        Self {
            inner: AccelGuard::new(),
        }
    }

    fn reset(&mut self) {
        self.inner.reset();
    }

    fn push(&mut self, t: f64, q_rad: [f64; LEGS]) -> PyResult<()> {
        self.inner
            .push(t, &q_rad)
            .map_err(|e| GuardTripError::new_err(e.to_string()))
    }
}

#[pyfunction(name = "ramp")]
#[pyo3(signature = (cur, want, dt, v=None))]
fn py_ramp(
    cur: Option<[f64; LEGS]>,
    want: Option<[f64; LEGS]>,
    dt: f64,
    v: Option<[f64; LEGS]>,
) -> (Option<[f64; LEGS]>, Option<[f64; LEGS]>) {
    ramp(cur, want, dt, v)
}

#[pyfunction(name = "settle")]
#[pyo3(signature = (cur, dt, v=None))]
fn py_settle(
    cur: Option<[f64; LEGS]>,
    dt: f64,
    v: Option<[f64; LEGS]>,
) -> (Option<[f64; LEGS]>, Option<[f64; LEGS]>) {
    settle(cur, dt, v)
}

#[pyclass(name = "SourceSwitch")]
struct PySourceSwitch {
    inner: SourceSwitch,
}

#[pymethods]
impl PySourceSwitch {
    #[new]
    fn new(rate: f64) -> Self {
        Self {
            inner: SourceSwitch::new(rate),
        }
    }

    fn reset(&mut self) {
        self.inner.reset();
    }

    fn step(
        &mut self,
        q: [f64; LEGS],
        is_mode: bool,
        pose_known: bool,
        on: bool,
        t: f64,
    ) -> [f64; LEGS] {
        self.inner.step(
            q,
            SourceLabel {
                is_mode,
                pose_known,
            },
            on,
            t,
        )
    }

    #[getter]
    fn switches(&self) -> u64 {
        self.inner.switches
    }
}

#[pymodule(name = "sp2_core")]
fn sp2_py_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("LEGS", sp2_core::LEGS)?;
    m.add("HOST_HZ", sp2_core::HOST_HZ)?;
    m.add("IPC_PROTOCOL_VERSION", sp2_core::IPC_PROTOCOL_VERSION)?;
    m.add_function(wrap_pyfunction!(version_info, m)?)?;
    m.add_function(wrap_pyfunction!(py_crc16, m)?)?;
    m.add_function(wrap_pyfunction!(py_crc32, m)?)?;
    m.add_function(wrap_pyfunction!(py_cobs_encode, m)?)?;
    m.add_function(wrap_pyfunction!(py_cobs_decode, m)?)?;
    m.add_function(wrap_pyfunction!(py_ramp, m)?)?;
    m.add_function(wrap_pyfunction!(py_settle, m)?)?;
    m.add("GuardTrip", m.py().get_type::<GuardTripError>())?;
    m.add_class::<PyClockModel>()?;
    m.add_class::<PyCrankIK>()?;
    m.add_class::<PyAccelGuard>()?;
    m.add_class::<PySourceSwitch>()?;
    Ok(())
}
