"""Leerer ILIAS-Unterordner ist kein Strukturfehler (Issue #55)."""

from __future__ import annotations

from .conftest import PASSWORD, TOTP, USERNAME, HhnHarness, assert_no_external_network
from .fake_hhn import HhnWorld
from .helpers import ok_json


def test_ls_empty_solutions_folder_continues_with_siblings(tmp_path):
    """Coding Exercises/Solutions ist leer (ohne .ilNoItems); Aufgabe 1 bleibt sichtbar."""

    world = HhnWorld(username=USERNAME, password=PASSWORD, totp=TOTP)
    world.extra_items[900101] = [{"type": "fold", "ref_id": 900250, "title": "Coding Exercises"}]
    world.container_modes[900251] = "empty_bare"
    world.start()
    try:
        harness = HhnHarness(tmp_path, world)
        login = harness.login()
        assert login.exit_code == 0, str(login)
        data = ok_json(harness.run("ls", "900101", "--json"))
        # kein parse_error, Geschwister in Coding Exercises sind da
        assert data.get("ok") is not False
        modules = [m for s in data["sections"] for m in s.get("modules", [])]
        coding = next(m for m in modules if m.get("name") == "Coding Exercises")
        children = coding.get("children") or []
        names = [c.get("name") for c in children]
        assert "Solutions" in names, names
        assert "Aufgabe 1" in names, names
        solutions = next(c for c in children if c["name"] == "Solutions")
        assert solutions.get("children") in ([], None) or list(solutions.get("children") or []) == []
        assert_no_external_network(harness)
    finally:
        world.stop()

