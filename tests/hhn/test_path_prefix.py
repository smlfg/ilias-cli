"""base_url mit Pfad-Präfix gilt auch für courses/ls/download (Issue #41)."""

from __future__ import annotations

from .conftest import PASSWORD, TOTP, USERNAME, HhnHarness, assert_no_external_network
from .fake_hhn import HhnWorld
from .helpers import ok_json


def test_courses_and_ls_keep_path_prefix(tmp_path):
    """login/status/courses/ls müssen /ilias/ilias.php anfragen, nicht /ilias.php."""

    world = HhnWorld(username=USERNAME, password=PASSWORD, totp=TOTP, ilias_prefix="/ilias")
    world.start()
    try:
        harness = HhnHarness(tmp_path, world)
        login = harness.login("--json")
        assert login.exit_code == 0, str(login)

        n_before = len(world.requests)
        courses = ok_json(harness.run("courses", "--json"))
        assert courses["count"] > 0
        membership = [
            req
            for req in world.requests[n_before:]
            if req.server == "ilias"
            and (req.query.get("baseClass", [""])[0].lower() == "ilmembershipoverviewgui")
        ]
        assert membership, "kein Request auf die Kursübersicht"
        assert membership[-1].path == "/ilias/ilias.php", membership[-1].path

        n_before = len(world.requests)
        listing = harness.run("ls", "900101", "--json")
        assert listing.exit_code == 0, str(listing)
        repo = [
            req
            for req in world.requests[n_before:]
            if req.server == "ilias"
            and req.path.endswith("/ilias.php")
            and (req.query.get("baseClass", [""])[0].lower() == "ilrepositorygui")
        ]
        assert repo, "kein Request auf den Kurscontainer"
        assert all(req.path == "/ilias/ilias.php" for req in repo), [req.path for req in repo]
        assert_no_external_network(harness)
    finally:
        world.stop()
