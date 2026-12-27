"""Model prices and public repositories, with made-up answers instead of the network."""

import asyncio
from urllib.error import HTTPError, URLError

import pytest

from kirabridge.browser import cards, linked, public_data, statuspage


def model(name, prompt, completion, **more):
    pricing = {"prompt": prompt, "completion": completion}
    return {"id": name, "name": name.upper(), "created": 1, "pricing": pricing, **more}


MODELS = [
    model("a/teuer", "0.00001", "0.00003", context_length=1_000_000, created=3),
    model("a/billig", "0.0000001", "0.0000004", context_length=8_000, created=2),
    model("a/frei:free", "0", "0", context_length=32_000),
    model("a/lied", "0", "0"),
    model("openrouter/auto", "-1", "-1"),
    model("a/bild", "0.000002", "0.000002", architecture={"input_modalities": ["text", "image"]}),
]


@pytest.fixture
def ask(tmp_path):
    desk = cards.Desk(tmp_path)
    return lambda card, **given: asyncio.run(desk.run(card, given))


@pytest.fixture
def listed(monkeypatch):
    monkeypatch.setattr(public_data, "fetch", lambda *_: {"data": MODELS})


def names(answer):
    return [m["id"] for m in answer["modelle"]]


def test_models_are_filtered_and_sorted(ask, listed):
    found = ask("openrouter.modelle")
    assert names(found) == ["a/frei:free", "a/billig", "a/bild", "a/teuer"]
    assert found["ohne_festen_preis"] == 2
    assert found["modelle"][1]["ausgabe_usd_je_million"] == 0.4
    assert names(ask("openrouter.modelle", kostenlos="ja")) == ["a/frei:free"]
    assert names(ask("openrouter.modelle", bilder="ja")) == ["a/bild"]
    assert names(ask("openrouter.modelle", kontext="10.000", sortierung="Kontext")) == [
        "a/teuer",
        "a/frei:free",
    ]
    assert names(ask("openrouter.modelle", suche="TEUER a/")) == ["a/teuer"]
    assert ask("openrouter.modelle", suche="nix")["gefunden"] == 0
    assert not ask("openrouter.modelle", sortierung="schön")["ok"]


def test_costs_are_worked_out_and_never_guessed(ask, listed):
    answer = ask("openrouter.kosten", modell="a/teuer", eingabe="10.000", ausgabe=1000, anzahl=3)
    assert answer["usd_je_anfrage"] == 0.13 and answer["usd"] == 0.39
    assert ask("openrouter.kosten", modell="teuer", eingabe=1, ausgabe=1)["aehnlich"] == ["a/teuer"]
    for name in ("a/lied", "openrouter/auto"):
        answer = ask("openrouter.kosten", modell=name, eingabe=1, ausgabe=1)
        assert answer["fehler"] == "preis_offen"
    assert not ask("openrouter.kosten", modell="a/teuer", eingabe="-5", ausgabe=1)["ok"]


def test_a_repository_is_read_without_mixing_issues_and_pull_requests(ask, monkeypatch):
    entry = {"number": 1, "title": "T", "created_at": "a", "updated_at": "b", "html_url": "l"}
    asked = []

    def fetch(address, *_):
        asked.append(address)
        return [entry, {**entry, "number": 2, "pull_request": {}}]

    monkeypatch.setattr(public_data, "fetch", fetch)
    answer = ask("github.lesen", repository="https://github.com/a/b", art="Issues")
    assert [i["nummer"] for i in answer["offen"]] == [1] and not answer["weitere"]
    assert asked == ["https://api.github.com/repos/a/b/issues?state=open&per_page=100"]
    for wrong in ("a", "a/..", "a/b/c", "a/b?x=1"):
        assert not ask("github.lesen", repository=wrong)["ok"]
    assert len(asked) == 1


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (HTTPError("u", 404, "x", {}, None), "nicht_oeffentlich"),
        (HTTPError("u", 403, "x", {}, None), "zu_viele_abfragen"),
        (HTTPError("u", 500, "x", {}, None), "github_unklar"),
        (URLError("x"), "github_unklar"),
    ],
)
def test_a_refusal_of_github_is_told_apart(ask, monkeypatch, error, code):
    def fetch(*_):
        raise error

    monkeypatch.setattr(public_data, "fetch", fetch)
    assert ask("github.lesen", repository="a/b")["fehler"] == code
    if isinstance(error, URLError):
        assert ask("openrouter.modelle")["fehler"] == "liste_unbekannt"


@pytest.mark.parametrize("name", [n for n in linked.SITES if "status" in linked.SITES[n]])
def test_the_state_names_what_is_broken_and_admits_not_knowing(ask, monkeypatch, name):
    page = {
        "page": {"updated_at": "jetzt"},
        "status": {"indicator": "major"},
        "components": [
            {"name": "Suche", "status": "major_outage"},
            {"name": "Rest", "status": "operational"},
        ],
        "incidents": [],
        "scheduled_maintenances": [],
    }
    monkeypatch.setattr(statuspage, "fetch", lambda address: page)
    answer = ask(f"{name}.stand")
    assert answer["zustand"] == "große Störung"
    assert answer["gestoert"] == [{"dienst": "Suche", "zustand": "gestört"}]
    monkeypatch.setattr(statuspage, "fetch", lambda address: {})
    assert ask(f"{name}.stand")["fehler"] == "status_unbekannt"
