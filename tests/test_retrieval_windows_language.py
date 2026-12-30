"""Windows discovery against packaged cards in a disposable, offline catalog."""

import os
from pathlib import Path

import pytest

from kirabridge.appcards import library, runtime, search


@pytest.fixture(scope="module")
def windows(tmp_path_factory):
    if not os.environ.get("ATLAS"):
        pytest.skip("requires offline App Atlas source checkout via ATLAS")
    root = tmp_path_factory.mktemp("windows-language")
    library.add_source(root, Path(os.environ["ATLAS"]) / "dist" / "windows")
    return root


@pytest.fixture
def lookup(windows, monkeypatch):
    monkeypatch.setattr(runtime, "host_platform", lambda: "windows")
    monkeypatch.setattr(runtime, "ranked", lambda _: pytest.fail("must not probe the host"))

    def find(query, app=None, **filters):
        return search.find(windows, query, app=app, catalog_only=True, **filters)["results"]

    return find


@pytest.mark.parametrize(
    ("query", "app", "expected"),
    [
        (
            "Wo liegt die heruntergeladene Installationsdatei? Markier sie mir im Explorer.",
            None,
            "file.reveal",
        ),
        ("Rechne im Windows-Taschenrechner 46 mal 13.", None, "math.multiply"),
        (
            "Zieh die Versandkosten von 8 Euro vom Gesamtbetrag von 63 Euro ab.",
            "Microsoft.WindowsCalculator",
            "math.subtract",
        ),
        (
            "Ich brauche die Grafik als BMP. Kannst du sie in Paint umwandeln?",
            None,
            "image.convert",
        ),
        ("Wo ist mein Dokument? Bitte markiere es.", "Explorer", "file.reveal"),
        ("Wie viel sind 7 mal 3,5 im Rechner?", None, "math.multiply"),
        ("Ziehe den Rabatt vom Preis ab.", "Rechner", "math.subtract"),
        ("Zieh mal 3,50 vom Betrag von 12 ab.", "Rechner", "math.subtract"),
        ("Berechne mal die Summe der beiden Beträge.", "Rechner", "math.add"),
        ("Ich benötige das Bild als PNG. Bitte konvertiere es.", "Paint", "image.convert"),
        ("Where is the receipt? Highlight the file in Explorer.", None, "file.reveal"),
        ("Show me where this file is in Windows Explorer and highlight it.", None, "file.reveal"),
        ("Please show the document and select it.", "Explorer", "file.reveal"),
        ("Reveal the file in its folder.", "Explorer", "file.reveal"),
        ("What is 83 times 9?", "Calculator", "math.multiply"),
        ("Subtract the tax from the gross amount.", "Calculator", "math.subtract"),
        ("The picture is a bitmap. Convert it to PNG in Paint.", None, "image.convert"),
    ],
)
def test_windows_requests(lookup, query, app, expected):
    (hit,) = lookup(query, app)
    assert hit["action_id"] == expected
    assert hit["effect"] == "write" and hit["available"] is None
    assert not lookup(query, app, effect="read")
    assert not lookup(query, app, surface="unrelated.mask")


@pytest.mark.parametrize(
    ("query", "app"),
    [
        ("Wo kann ich die Datei markieren?", "Explorer"),
        ("Die Datei liegt im Downloadordner. Wie kann ich sie markieren?", "Explorer"),
        ("Wo liegt die Datei? Markier sie bitte nicht.", "Explorer"),
        ("Wo liegt die Datei? Markiere sie oder lösche sie.", "Explorer"),
        ("Wo liegt die Datei? Markiere sie und verschiebe sie.", "Explorer"),
        ("Wo liegt der Ordner? Bitte markiere ihn.", "Explorer"),
        ("Where can I highlight this file?", "Explorer"),
        ("Show me where this file is in Windows Explorer and move it.", None),
        ("Show the file and highlight it and delete it.", "Explorer"),
        ("Wo ist diese Datei? Kannst du mir erklären, wie ich sie markiere?", "Explorer"),
        ("Ich brauche ein Bild als BMP. Wie kann ich es umwandeln?", "Paint"),
        ("Ich brauche das Bild als PNG. Wandle es nicht um.", "Paint"),
        ("Ich brauche ein Bild als SVG. Kannst du es umwandeln?", "Paint"),
        ("Ich brauche die Grafik als BMP. Soll ich sie konvertieren?", "Paint"),
        ("Bitte mal die Zahl 32", "Rechner"),
        ("Rechne 31 mal 7 oder teile durch 4.", "Rechner"),
        ("Rechne 4 mal 8 plus 3.", "Rechner"),
        ("Rechne 5 mal 7 geteilt durch 2.", "Rechner"),
        ("Rechne 8 mal 9 + 12.", "Rechner"),
        ("Rechne 9 mal 8 mal 7.", "Rechner"),
        ("Geht es um 5 mal 7 Pixel?", "Rechner"),
        ("Ziehe den Rabatt nicht vom Preis ab.", "Rechner"),
        ("Zieh den Rabatt vom Gesamtpreis ab oder addiere ihn.", "Rechner"),
        ("Zieh 10 von 20 ab und addiere noch 4.", "Rechner"),
        ("Rechne 14 mal 4.", "Explorer"),
        ("Zieh den Rabatt vom Preis ab.", "Paint"),
    ],
)
def test_no_write_suggestion_for_questions_conflicts_or_missing_context(lookup, query, app):
    assert not [hit for hit in lookup(query, app) if hit["effect"] != "read"]
