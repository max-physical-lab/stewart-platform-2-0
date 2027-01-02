"""tools/pyright_scope.py: lint's type check on a branch covers the importers of what changed, so a name removed from a module is
caught where it is still imported."""

from tools.pyright_scope import scope


def test_a_changed_module_brings_its_importers():
    got = scope(["hw/camera.py"])
    assert "hw/camera.py" in got and "plant/sightline.py" in got  # sightline imports from hw.camera


def test_a_deleted_module_brings_its_importers_and_not_itself():
    got = scope(["host/base/machines.py", "no/such/module_gone.py"])
    assert "no/such/module_gone.py" not in got
    assert any(f.startswith("host/") and f != "host/base/machines.py" for f in got)
