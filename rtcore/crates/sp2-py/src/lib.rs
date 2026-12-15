//! Python bindings (`sp2_core`) exposing `sp2-core` via PyO3 so offline
//! simulation, evaluation, and the live Rust daemon run one implementation.

use pyo3::prelude::*;

#[pyfunction]
fn version_info() -> (usize, f64, u16) {
    (
        sp2_core::LEGS,
        sp2_core::HOST_HZ,
        sp2_core::IPC_PROTOCOL_VERSION,
    )
}

#[pymodule(name = "sp2_core")]
fn sp2_py_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("LEGS", sp2_core::LEGS)?;
    m.add("HOST_HZ", sp2_core::HOST_HZ)?;
    m.add("IPC_PROTOCOL_VERSION", sp2_core::IPC_PROTOCOL_VERSION)?;
    m.add_function(wrap_pyfunction!(version_info, m)?)?;
    Ok(())
}
