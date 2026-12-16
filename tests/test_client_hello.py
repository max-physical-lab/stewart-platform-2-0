"""`hello` as an agent reads it (#793): a few keys and the names of the rest; `--full` prints every key but the verbs."""

from host.client.asks import hello_said

HELLO = {
    "machine": "emu",
    "kind": "emu",
    "home": [0] * 6,
    "modes": ["idle"],
    "build": "b1",
    "machineInfo": {"rig": "platform"},
}
PAGES = {"generators": {}, "joints": [1], "verbs": [{"type": "move"}]}  # (what only the pages read)


def test_hello_says_what_an_agent_reads_and_names_the_rest():
    said = hello_said({**HELLO, **PAGES}, full=False)
    assert said["omitted"] == ["generators", "joints", "machineInfo"] and "--full" in said["note"]
    assert {k: said[k] for k in ("rig", "machine", "kind", "home", "modes", "build")} == {
        "rig": "platform",
        **{k: HELLO[k] for k in HELLO if k != "machineInfo"},
    }
    assert not {"generators", "joints", "verbs", "machineInfo"} & set(said)


def test_hello_full_is_every_key_but_the_verbs():
    assert hello_said({**HELLO, **PAGES}, full=True) == {**HELLO, "generators": {}, "joints": [1]}
