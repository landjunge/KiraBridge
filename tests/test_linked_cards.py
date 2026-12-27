"""The websites that are only linked to. Nothing reaches a website, Chrome or the clipboard."""

import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from kirabridge.browser import cards, finding, linked
from kirabridge.browser.store import fold

NAMES = sorted(linked.SITES)
SHOPS = [n for n in NAMES if "bedingungen" in linked.SITES[n]]
FUNCTIONS = Path(linked.__file__).parent / "sites"


@pytest.fixture
def desk(tmp_path):
    made = cards.Desk(tmp_path)
    made.opened, made.copied = [], []
    made.open_link = made.opened.append
    made.copy = lambda text: made.copied.append(text) or True
    return made


def ask(desk, card, **params):
    return asyncio.run(desk.run(card, params))


def query(link):
    return {k: v[0] for k, v in parse_qs(urlsplit(link).query).items()}


def test_all_agreed_websites_are_there():
    assert set(NAMES) == {
        *("reverb", "suno", "openrouter", "youtube", "telegram", "facebook", "tiktok"),
        *("instagram", "github", "reddit", "linkedin"),
        *("aliexpress", "alibaba", "amazon", "refurbed", "backmarket", "rebuy"),
        *("lapstore", "buyzoxs"),
    }


@pytest.mark.parametrize("name", NAMES)
def test_every_place_opens_and_every_other_word_leads_to_one(desk, name):
    site = linked.SITES[name]
    assert ask(desk, f"{name}.oeffnen")["link"] == site["orte"]["start"][1]
    for place, (title, link) in site["orte"].items():
        assert place == fold(place) and link.startswith("https://")
        assert ask(desk, f"{name}.oeffnen", ort=place.upper())["geoeffnet"] == title
    for word, place in site.get("woerter", {}).items():
        assert word == fold(word) and word not in site["orte"], word
        assert place in site["orte"] or place in site.get("namen", {}), place


@pytest.mark.parametrize("name", NAMES)
def test_foreign_and_risky_links_stay_shut(desk, name):
    host = linked.SITES[name]["hosts"][0]
    assert ask(desk, f"{name}.oeffnen", ort=f"https://{host}/abc?utm=1#x")["link"] == (
        f"https://{host}/abc"
    )
    count = len(desk.opened)
    for wrong in (
        "Lagerfeuer",
        "https://evil.example/abc",
        f"https://{host}.evil.example/abc",
        f"https://{host}@evil.example/abc",
        f"https://{host}:8443/abc",
        f"http://{host}/abc",
        f"https://{host}/abc\nhttps://evil.example",
        f"https://{host}/login?next=/",
        f"https://{host}/logout",
        f"https://{host}/de/signout/",
        f"https://{host}/accounts/logout/",
        f"https://{host}/oauth/authorize?client_id=1",
        "https://[",
    ):
        assert not ask(desk, f"{name}.oeffnen", ort=wrong)["ok"], wrong
    assert len(desk.opened) == count


@pytest.mark.parametrize("name", NAMES)
def test_a_text_is_laid_ready_as_written_and_what_is_too_long_is_named(desk, name):
    for kind, rule in linked.SITES[name]["texte"].items():
        answer = ask(desk, f"{name}.text", text="Ein guter Text", art=kind)
        assert answer["beanstandet"] == [] and answer["veroeffentlicht"] is False
        assert desk.copied[-1] == "Ein guter Text"
        if most := rule.get("hoechstens"):
            assert ask(desk, f"{name}.text", text="ä" * most, art=kind)["beanstandet"] == []
            assert ask(desk, f"{name}.text", text="ä" * (most + 1), art=kind)["beanstandet"]
    assert not ask(desk, f"{name}.text", text=" ")["ok"]
    assert not ask(desk, f"{name}.text", text="x", art="gedicht")["ok"]
    assert not desk.opened


@pytest.mark.parametrize("name", NAMES)
def test_the_limits_name_reason_costs_sources_and_a_way_out(desk, name):
    answer = ask(desk, f"{name}.grenzen")
    for part in ("nicht_moeglich", "grund", "kostet", "quellen", "stand", "stattdessen"):
        assert answer[part], part
    assert not desk.opened and not desk.copied


@pytest.mark.parametrize("name", [n for n in NAMES if "suche" in linked.SITES[n]])
def test_a_search_carries_the_words_and_known_filters_only(desk, name):
    search = linked.SITES[name]["suche"]
    answer = ask(desk, f"{name}.suchen", suche="Rock & Roll  50%")
    if search.get("im_pfad"):
        assert urlsplit(answer["link"]).path.endswith("-Rock-Roll-50.html")
        assert not ask(desk, f"{name}.suchen", suche="/../")["ok"]
    else:
        wanted = f"{search.get('davor', '')} Rock & Roll 50%".strip()
        assert query(answer["link"])[search["wort"]] == wanted
    for filter_, rule in search.get("filter", {}).items():
        for value, meant in rule.get("werte", {}).items():
            link = ask(desk, f"{name}.suchen", suche="x", **{filter_: value.upper()})["link"]
            assert value == fold(value) and "_link" not in link
            assert link.startswith(meant.get("_link", search["link"]) + "?")
            assert query(link).items() >= {k: v for k, v in meant.items() if k != "_link"}.items()
    count = len(desk.opened)
    assert not ask(desk, f"{name}.suchen", suche=" ")["ok"]
    assert not ask(desk, f"{name}.suchen", suche="x" * 201)["ok"]
    for filter_ in search.get("filter", {}):
        assert not ask(desk, f"{name}.suchen", suche="x", **{filter_: "vielleicht"})["ok"]
    assert len(desk.opened) == count


@pytest.mark.parametrize(
    ("card", "given", "link"),
    [
        (
            "reverb.suchen",
            {"suche": "Juno", "hoechstens": "1.250,50"},
            "https://reverb.com/marketplace?query=Juno&price_max=1250.50",
        ),
        (
            "github.suchen",
            {"suche": "absturz", "repository": "https://github.com/a/b"},
            "https://github.com/search?type=issues&q=repo%3Aa%2Fb+absturz",
        ),
        (
            "reddit.suchen",
            {"suche": "band", "community": "r/synths", "zeit": "Jahr"},
            "https://www.reddit.com/r/synths/search/?restrict_sr=1&q=band&t=year",
        ),
        (
            "aliexpress.suchen",
            {"suche": "Display MacBook A2338", "hoechstens": 200},
            "https://www.aliexpress.com/w/wholesale-Display-MacBook-A2338.html?maxPrice=200",
        ),
        (
            "amazon.suchen",
            {"suche": "Monitor", "bereich": "B-Ware", "hoechstens": "150", "sortierung": "Preis"},
            "https://www.amazon.de/s?k=Monitor&i=warehouse-deals&high-price=150&s=price-asc-rank",
        ),
        (
            "backmarket.suchen",
            {"suche": "MacBook Pro"},
            "https://www.backmarket.de/de-de/search?q=MacBook+Pro",
        ),
        (
            "lapstore.suchen",
            {"suche": "T14"},
            "https://www.lapstore.de/search.php?searcharg=T14",
        ),
        ("amazon.oeffnen", {"ort": "B-Ware"}, "https://www.amazon.de/b?node=8872699031"),
        ("telegram.oeffnen", {"ort": "Chat", "name": "@durov"}, "https://t.me/durov"),
        ("youtube.oeffnen", {"ort": "kanal", "name": "@abc"}, "https://www.youtube.com/@abc"),
        (
            "youtube.oeffnen",
            {"ort": "https://www.youtube.com/watch?v=abc&si=xyz"},
            "https://www.youtube.com/watch?v=abc",
        ),
        (
            "github.oeffnen",
            {"ort": "https://github.com/a/b/tree/main/src/auth/login"},
            "https://github.com/a/b/tree/main/src/auth/login",
        ),
        (
            "openrouter.oeffnen",
            {"ort": "Modell", "name": "a/b-1:free"},
            "https://openrouter.ai/a/b-1:free",
        ),
        (
            "github.entwurf",
            {"ziel": "a/b", "titel": "Knopf & Tür", "text": "1\n2"},
            "https://github.com/a/b/issues/new?title=Knopf+%26+T%C3%BCr&body=1%0A2",
        ),
        ("telegram.entwurf", {"ziel": "@durov", "text": "Hallo"}, "https://t.me/durov?text=Hallo"),
        (
            "reddit.entwurf",
            {"ziel": "r/diy", "titel": "Regal"},
            "https://www.reddit.com/r/diy/submit?type=TEXT&title=Regal",
        ),
    ],
)
def test_the_addresses(desk, card, given, link):
    answer = ask(desk, card, **given)
    assert answer["ok"], answer
    assert desk.opened == [link] and answer.get("gesendet", False) is False


@pytest.mark.parametrize(
    ("card", "given"),
    [
        ("github.oeffnen", {"ort": "repository", "name": "a/b/../../settings"}),
        ("github.oeffnen", {"ort": "start", "name": "a/b"}),
        ("youtube.oeffnen", {"ort": "studio analytics", "name": "meiner"}),
        ("reddit.suchen", {"suche": "x", "community": "a/../b"}),
        ("telegram.entwurf", {"ziel": "+491701234567", "text": "Hallo"}),
        ("github.entwurf", {"ziel": "a/b", "titel": "x", "text": "ghp_" + "a" * 36}),
        ("github.entwurf", {"ziel": "a/b", "titel": "x", "text": "ü" * 5000}),
    ],
)
def test_what_is_unclear_or_secret_opens_nothing(desk, card, given):
    assert not ask(desk, card, **given)["ok"]
    assert not desk.opened


@pytest.mark.parametrize("name", SHOPS)
def test_a_shop_tells_conditions_warranty_and_who_sells(desk, name):
    answer = ask(desk, f"{name}.bedingungen")
    for part in ("garantie", "rueckgabe", "versand", "verkaeufer", "achten", "quellen", "stand"):
        assert answer[part], part
    assert "zustaende" in answer and not desk.opened


def test_a_name_in_two_words_means_the_website_and_its_parts_do_not():
    assert finding.find("Open Back Market")[0]["id"] == "backmarket.oeffnen"
    assert all(f["website"] == "ebay" for f in finding.find("Go back to my eBay watch list"))


def test_contact_data_secrets_and_too_many_hashtags_are_named(desk):
    def named(card, text, **more):
        return " ".join(ask(desk, card, text=text, **more)["beanstandet"])

    assert "Telefonnummer" in named("reverb.text", "Ruf an: 0171 234 56 78")
    assert "Link" in named("reverb.text", "Mehr auf meinshop.de")
    assert named("reverb.text", "Baujahr 1984, 1.200,00 Euro, 24 Bünde") == ""
    assert "Schlüssel" in named("openrouter.text", "Nutze sk-or-v1-" + "a" * 40)
    assert "Hashtags" in named("instagram.text", "#a #b #c #d #e #f")
    assert named("instagram.text", "#a #b #c #d #e") == ""


@pytest.mark.parametrize("name", NAMES)
def test_every_function_leads_to_cards_that_exist(name):
    site = json.loads((FUNCTIONS / f"{name}.json").read_text("utf-8"))
    used = {step for f in site["funktionen"] for step in f["ablauf"]}
    assert used - {"angebote.suchen"} == {c for c in cards.CARDS if c.startswith(f"{name}.")}
    assert all(cards.without_browser(c) for c in used)
    assert finding.find(site["name"])[0]["id"] == f"{name}.oeffnen"


@pytest.mark.parametrize(
    ("request_", "function"),
    [
        ("Such auf Reverb eine gebrauchte Telecaster bis 900", "reverb.suchen"),
        ("Generiere mir den Song bei Suno", "suno.grenzen"),
        ("Zeig kostenlose Modelle bei OpenRouter", "openrouter.modelle"),
        ("Leg mir bei OpenRouter einen API-Key an", "openrouter.grenzen"),
        ("Öffne YouTube Studio", "youtube.oeffnen"),
        ("Such in meinen Telegram-Chats nach der Adresse", "telegram.grenzen"),
        ("Poste das auf Facebook", "facebook.grenzen"),
        ("Schreib eine TikTok-Beschreibung mit Hashtags", "tiktok.text"),
        ("Wie viele Follower habe ich bei Instagram?", "instagram.grenzen"),
        ("Merge den Pull Request auf GitHub", "github.grenzen"),
        ("Ist Reddit gerade gestört?", "reddit.stand"),
        ("Such auf AliExpress ein Display für MacBook A2338", "aliexpress.suchen"),
        ("Gibt es bei Alibaba eine Mindestmenge?", "alibaba.bedingungen"),
        ("Such bei Amazon B-Ware Sony Kopfhörer bis 200", "amazon.suchen"),
        ("Wie lange ist die Garantie bei Refurbed?", "refurbed.bedingungen"),
        ("Beobachte den Preis bei Back Market", "backmarket.grenzen"),
        ("Such bei Rebuy ein gebrauchtes MacBook Air", "rebuy.suchen"),
        ("Was bedeutet StoreDeal bei LapStore?", "lapstore.bedingungen"),
        ("Kauf das Handy bei buyZOXS", "buyzoxs.grenzen"),
        ("Such auf LinkedIn Jobs als Tontechniker in Hamburg", "linkedin.suchen"),
    ],
)
def test_everyday_sentences_find_the_function(request_, function):
    assert finding.find(request_)[0]["id"] == function


def test_these_websites_are_found_only_when_named():
    for request_ in ("Spiel Musik ab", "Schreib einen Songtext", "Such mir ein Repository"):
        assert not {f["website"] for f in finding.find(request_)} & set(NAMES), request_
