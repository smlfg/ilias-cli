"""URL-Auflösung gegen ``base_url`` mit optionalem Pfad-Präfix (Issue #41).

``base_url`` darf laut INTERFACE.md §4 einen Pfad-Präfix haben ("darf einen
Pfad-Präfix haben wie ``https://host/ilias``"). Der Präfix darf beim Auflösen
der HTML-Pfade (``/ilias.php?…``) nicht verloren gehen.
"""

from __future__ import annotations

from ilias_core.ilias_html.fetch import join_base_url


def test_join_base_url_keeps_path_prefix():
    base = "http://127.0.0.1:1234/ilias"
    assert join_base_url(base, "/ilias.php?baseClass=x") == f"{base}/ilias.php?baseClass=x"
    assert join_base_url(base, "ilias.php?baseClass=x") == f"{base}/ilias.php?baseClass=x"


def test_join_base_url_without_prefix():
    base = "https://ilias.example.org"
    assert join_base_url(base, "/ilias.php") == "https://ilias.example.org/ilias.php"
    assert join_base_url(base, "ilias.php") == "https://ilias.example.org/ilias.php"


def test_join_base_url_keeps_absolute_url():
    base = "http://127.0.0.1:1234/ilias"
    absolute = "https://ilias.example.org/ilias/ilias.php?ref_id=7"
    assert join_base_url(base, absolute) == absolute


def test_join_base_url_does_not_duplicate_prefix():
    """Ein Pfad, der den Präfix schon enthält, wird nicht verdoppelt."""
    base = "http://127.0.0.1:1234/ilias"
    assert join_base_url(base, "/ilias/ilias.php?ref_id=7") == f"{base}/ilias.php?ref_id=7"
