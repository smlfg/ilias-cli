"""Harte Byte-Obergrenze pro Seitenabruf im ``Fetcher`` (SEC-25, Issue #50).

Der Fake-Server liefert eine übergroße Seite; der Fetcher muss abbrechen
(Exit 5 ``response_too_large``) und darf die Seite **nicht** teilweise
weitergeben.
"""

from __future__ import annotations

import pytest
from hhn.fake_hhn import HhnWorld

from ilias_core.config import Config
from ilias_core.errors import ResponseTooLargeError
from ilias_core.ilias_html.fetch import DEFAULT_MAX_RESPONSE_BYTES, Fetcher

MEMBERSHIP_URL = "/ilias.php?baseClass=ilmembershipoverviewgui"
CONTAINER_URL = "/ilias.php?baseClass=ilrepositorygui&ref_id=900101"
FILE_URL = "/ilias.php?baseClass=ilrepositorygui&cmdClass=ilObjFileGUI&cmd=sendfile&ref_id=900101"


class _Store:
    """Minimaler Session-Speicher mit gültiger Session des Fakes."""

    def load(self):
        return {"PHPSESSID": "sess-valid-0001"}


@pytest.fixture
def world():
    w = HhnWorld(username="test.user", password="not-a-real-password", totp="000000").start()
    w.valid_sessions.add("sess-valid-0001")
    yield w
    w.stop()


def _fetcher(world: HhnWorld, monkeypatch, *, max_bytes: str | None = "4096") -> Fetcher:
    monkeypatch.setenv("ILIAS_CLI_REQUEST_INTERVAL", "0")
    if max_bytes is None:
        monkeypatch.delenv("ILIAS_CLI_MAX_RESPONSE_BYTES", raising=False)
    else:
        monkeypatch.setenv("ILIAS_CLI_MAX_RESPONSE_BYTES", max_bytes)
    config = Config(base_url=world.ilias_base, instance="hhn")
    return Fetcher(config, _Store())


def test_get_aborts_on_oversized_membership_page(world, monkeypatch):
    """Übergroße Antwort vom Fake -> Exit 5 ``response_too_large``, kein Parser-Ergebnis."""

    world.membership_mode = "oversized"
    fetcher = _fetcher(world, monkeypatch)
    with pytest.raises(ResponseTooLargeError) as excinfo:
        fetcher.get(MEMBERSHIP_URL, label="Mitgliedschaften")
    err = excinfo.value
    assert err.exit_code == 5
    assert err.code == "response_too_large"
    assert "ILIAS_CLI_MAX_RESPONSE_BYTES" in (err.hint or "")
    assert fetcher.request_count == 1


def test_get_aborts_on_oversized_container_page(world, monkeypatch):
    """Auch eine übergroße Kursseite bricht ab (kein Teilergebnis)."""

    world.container_modes[900101] = "oversized"
    fetcher = _fetcher(world, monkeypatch)
    with pytest.raises(ResponseTooLargeError) as excinfo:
        fetcher.get(CONTAINER_URL, label="Kursseite")
    assert excinfo.value.exit_code == 5
    assert excinfo.value.code == "response_too_large"


def test_page_below_limit_is_returned(world, monkeypatch):
    """Unterhalb der Obergrenze wird die Seite wie bisher geliefert."""

    fetcher = _fetcher(world, monkeypatch, max_bytes="1048576")
    page = fetcher.get(MEMBERSHIP_URL, label="Mitgliedschaften")
    assert "Meine Kurse und Gruppen" in page.html
    assert fetcher.request_count == 1


def test_default_limit_applies_without_env(world, monkeypatch):
    """Ohne Env gilt die harte Obergrenze von 10 MiB."""

    fetcher = _fetcher(world, monkeypatch, max_bytes=None)
    assert fetcher.max_response_bytes == DEFAULT_MAX_RESPONSE_BYTES


def test_invalid_limit_falls_back_to_default(world, monkeypatch):
    """Ein unbrauchbarer Env-Wert darf die harte Obergrenze nicht aufheben."""

    fetcher = _fetcher(world, monkeypatch, max_bytes="0")
    assert fetcher.max_response_bytes == DEFAULT_MAX_RESPONSE_BYTES


def test_download_aborts_on_oversized_page_and_writes_nothing(world, monkeypatch, tmp_path):
    """Eine übergroße HTML-Antwort beim Download bricht ab: keine (Teil-)Datei bleibt."""

    world.file_modes[900101] = "oversized"
    fetcher = _fetcher(world, monkeypatch)
    dest = tmp_path / "datei.pdf"
    with pytest.raises(ResponseTooLargeError) as excinfo:
        fetcher.download(FILE_URL, dest, label="Datei")
    assert excinfo.value.exit_code == 5
    assert excinfo.value.code == "response_too_large"
    assert not dest.exists()
    assert not dest.with_name(dest.name + ".part").exists()
