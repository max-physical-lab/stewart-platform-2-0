# typings/ — type stubs for the native modules basedpyright cannot read (stubPath default)

- `mujoco/`: generated, `uv run --with pybind11-stubgen pybind11-stubgen mujoco -o <dir> --ignore-all-errors`, then keep
  `mujoco/` minus `cgl/` and `rendering/` (the wheel ships none). Regenerate on a mujoco bump (pinned `==` in pyproject).
- `cobs/`: handwritten, the C codec's `encode`/`decode`/`DecodeError` (the sdist ships no types; host/link/wireframe.py, #494).
- `coal/`: handwritten, only the calls the repo makes (the Boost.Python wheel's signatures are `*args, **kwargs`).
- OCP: the `cadquery-ocp-stubs` dev dependency (same version as `cadquery-ocp-novtk`).
