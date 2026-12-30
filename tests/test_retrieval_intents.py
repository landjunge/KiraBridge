"""Contract vocabulary and natural requests, entirely offline."""

import os
from pathlib import Path

import pytest

from kirabridge.appcards import library, retrieval, runtime, search


def test_contract_adds_words_only_to_the_bound_action_and_keeps_exact_ids():
    card = {"id": "test.music", "app": {"id": "test.music", "name": "Musicbox"}}
    actions = [
        {
            "id": name,
            "title": title,
            "params": {},
            "effect": "read",
            "routes": [{"kind": "adapter", "operation": name}],
        }
        for name, title in (("timeline", "Timeline"), ("details", "Details"))
    ]
    docs = [search.document(card, action, {}) for action in actions]
    item = {"card": card}
    calls = []

    def phrases(package, doc):
        assert package is item
        calls.append(doc["action"]["id"])
        if doc is docs[0]:
            return ["Einsatzmarken", "cue points", "Details"]
        return None

    plain = retrieval.Index([(item, docs)])
    rich = retrieval.Index([(item, docs)], enrichment=phrases)
    for query in ("Einsatzmarken", "cue points"):
        assert not plain.matches(query, None, None, None)[0]
        hits, _ = rich.matches(query, None, None, None)
        assert [(i, why) for _, i, why in hits] == [(0, ["contract"])]
        assert not rich.matches(query, None, "write", None)[0]
        assert not rich.matches(query, None, None, "absent")[0]
    assert not rich.matches("Keine Einsatzmarken anzeigen", None, None, None)[0]
    for key in ("details", "test.music/details"):
        assert rich.matches(key, None, None, None) == plain.matches(key, None, None, None)
    assert rich.postings["details"][0][0] < rich.postings["details"][1][0]
    assert calls == ["timeline", "details"]


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    if not os.environ.get("ATLAS"):
        pytest.skip("requires offline App Atlas source checkout via ATLAS")
    root = tmp_path_factory.mktemp("retrieval")
    for platform in ("macos", "windows"):
        library.add_source(root, Path(os.environ["ATLAS"]) / "dist" / platform)
    return root


@pytest.mark.parametrize(
    ("app", "query", "expected"),
    [
        ("com.apple.logic10", "Welche Frequenz in Kilohertz hat das Projekt?", "sample-rate"),
        ("com.apple.Photos", "Show pictures from the album Camping", "album-assets"),
        ("com.apple.Photos", "Neues Fotoalbum anlegen", "album-create"),
        ("com.apple.Safari", "Hol den Reiter mit der Wetterkarte nach ganz vorne", "select"),
        ("com.apple.Safari", "Was steht auf der geöffneten Webseite?", "get.document.text"),
        ("Microsoft.Paint", "The page is tilted left. Turn it clockwise.", "image.rotate_right"),
        ("Microsoft.Paint", "Drehe das Bild gegen den Uhrzeigersinn", None),
        ("Microsoft.Paint", "Rotate this image 180 degrees", None),
        ("Microsoft.Paint", "Do not rotate this page.", None),
        ("Microsoft.Windows.Explorer", "Was liegt im Archivordner?", "folder.list"),
        ("Microsoft.Windows.Explorer", "What's inside the invoices folder?", "folder.list"),
        ("Microsoft.WindowsCalculator", "I spent 21 out of 95. How much is left?", "math.subtract"),
        (
            "Microsoft.WindowsCalculator",
            "Wie lang ist die Seite eines Quadrats mit 49 Quadratmetern Fläche?",
            "math.square_root",
        ),
        ("Microsoft.WindowsCalculator", "Find the area of a square whose side is 8", "math.square"),
        (
            "Microsoft.WindowsCalculator",
            "I spent 20 dollars. Divide the remaining amount by 2.",
            "math.divide",
        ),
    ],
)
def test_context_qualifies_the_operation(catalog, monkeypatch, app, query, expected):
    platform = "macos" if app.startswith("com.apple.") else "windows"
    monkeypatch.setattr(runtime, "host_platform", lambda: platform)
    rows = search.find(catalog, query, app=app, catalog_only=True)["results"]
    if expected is None:
        assert not rows
    else:
        assert rows[0]["action_id"] == expected
        if expected.startswith("get."):
            assert all(row["effect"] == "read" for row in rows)
