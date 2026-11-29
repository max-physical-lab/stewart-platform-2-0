"""bench/jog_guard.py: the bench console (127.0.0.1) answers this computer's pages and curl, not another site's page."""

from bench.jog_guard import allowed

PORT = 8745
OWN = {"Host": f"127.0.0.1:{PORT}"}


def test_foreign_origin_refused():
    assert "Origin" in (allowed({**OWN, "Origin": "https://evil.example"}, PORT) or "")
    assert allowed({**OWN, "Origin": f"http://127.0.0.1:{PORT + 1}"}, PORT)  # another local port is another origin


def test_rebound_host_refused():
    assert "Host" in (allowed({"Host": f"evil.example:{PORT}"}, PORT) or "")  # DNS rebinding keeps the attacker's name
    assert allowed({}, PORT)  # no Host at all
    assert allowed({"Host": f"127.0.0.1:{PORT - 5}"}, PORT)  # another local port, as a Host header


def test_form_post_refused():
    form = {**OWN, "Origin": f"http://127.0.0.1:{PORT}", "Content-Type": "application/x-www-form-urlencoded"}
    assert "application/json" in (allowed(form, PORT, "POST") or "")
    assert allowed({**OWN, "Content-Type": "text/plain"}, PORT, "POST")  # a "simple" cross-site POST, no preflight
    assert allowed(OWN, PORT, "POST")


def test_loopback_json_ok():
    for host in ("127.0.0.1", "localhost", "[::1]"):
        assert allowed({"Host": f"{host}:{PORT}"}, PORT) is None  # curl: no Origin
        page = {"host": f"{host}:{PORT}", "origin": f"http://{host}:{PORT}", "content-type": "application/json; charset=utf-8"}
        assert allowed(page, PORT, "POST") is None  # header names are case-insensitive
