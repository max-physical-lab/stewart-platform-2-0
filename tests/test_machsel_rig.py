"""Only platform configurations may open a hub."""

import pytest

from host import server
from host.session import machsel


def test_crank_rig_is_refused_by_name_at_start(monkeypatch):
    monkeypatch.setenv("SP2_RIG", "crank-level")
    with pytest.raises(ValueError, match="SP2_RIG 'crank-level'.*#1570.*#1490.*platform"):
        server.make_app()


def test_platform_is_the_default_and_only_named_rig(monkeypatch):
    monkeypatch.delenv("SP2_RIG", raising=False)
    assert machsel.rig_kind() == "platform"
    monkeypatch.setenv("SP2_RIG", "platform")
    assert machsel.rig_kind() == "platform"

