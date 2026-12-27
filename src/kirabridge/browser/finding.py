"""Finds a function of a website from an everyday sentence, German or English.

The functions and their words come from the App Atlas (`sites/*.json`, made there with
`appatlas web export`). A rare word counts more than one that many functions share."""

import json
import math
import re
from functools import cache
from pathlib import Path

from .store import fold

FOLDER = Path(__file__).parent / "sites"
UNNAMED = "kleinanzeigen"  # meant when a request names no website and this one fits
# Found without being named as well. With every website in it, "play some music" would find one.
OFFERS = "angebote"  # searches the marketplaces that may be read, so it needs no name either
UNASKED = frozenset({UNNAMED, OFFERS, "discord", "ebay", "quoka"})
EMPTY = frozenset(
    "der die das den dem des ein eine einen einem einer eines ich du er sie es wir ihr mir mich "
    "dir dich uns ist sind war bin bist sein seine hat habe haben hast und oder aber auf aus bei "
    "bitte fur im in ins am an mit nach von vom vor zu zum zur zuerst nur noch schon so dass wenn "
    "uber gibt als wie was mal jetzt gerade heute morgen kannst konnte mochte will soll sollen "
    "neu neue neuen neuer neues "
    "mach mache machen gib zeig zeige mein meine meinen meiner meinem dein deine ihm sag nicht "
    "the a an my me i you it is are was be to of for on in at and or with this that these those "
    "please can could would do does did any some new now have has not no".split()
)
# Names of websites that are often written in two words. Taken apart, "back" would name one.
SPLIT = re.compile(
    r"\b(?:back[ -]market|ali[ -]express|lap[ -]store|buy[ -]zoxs|open[ -]router|you[ -]tube|"
    r"tik[ -]tok|git[ -]hub)"
)


@cache
def functions(folder: Path = FOLDER) -> list[dict]:
    found = []
    for path in sorted(folder.glob("*.json")):
        site = json.loads(path.read_text("utf-8"))
        found += [
            {**f, "website": site["website"], "seite": site["name"], "rubrik": site.get("rubrik")}
            for f in site["funktionen"]
        ]
    return found


def words(text: str) -> list[str]:
    text = SPLIT.sub(lambda name: re.sub(r"\W", "", name[0]), fold(text))
    return [w for w in re.findall(r"[a-z0-9]+", text) if w not in EMPTY]


def alike(a: str, b: str) -> float:
    """1 for the same word, less for the same stem or a part of a compound, else 0."""
    if a == b:
        return 1
    short, long = sorted((a, b), key=len)
    if len(short) < 4:
        return 0
    common = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), len(short))
    if common >= 4 and common >= len(short) - 2:
        return 0.8
    return 0.5 if len(short) >= 6 and short in long else 0


def weighed(entry: dict) -> dict[str, float]:
    """The words of a function. One that stands alone says more than one out of a phrase."""
    result = {}
    for language in ("de", "en"):
        for w in words(entry["titel"][language]):
            result[w] = max(result.get(w, 0), 0.6)
        for phrase in entry["worte"][language]:
            parts = [w for w in words(phrase) if len(w) > 2]
            for w in parts:
                result[w] = max(result.get(w, 0), 1 if " " not in phrase else 0.6)
    return result


def called(entry: dict) -> list[str]:
    """How a website is named in a request, with the usual misspelling."""
    names = words(f"{entry.get('website', '')} {entry.get('seite', '')}")
    return names + [w.replace("c", "k") for w in names if "c" in w]


def named(request: str) -> list[dict]:
    """All functions of the website a request names."""
    asked = set(words(request))
    return [f for f in functions() if asked & set(called(f))]


def find(request: str, offered: list[dict] | None = None, most: int = 3) -> list[dict]:
    """The functions that fit, best first. Empty when no word of the request is known."""
    offered = functions() if offered is None else offered
    if excludes_web(request, offered):
        return []
    asked = list(dict.fromkeys(words(request)))
    # Who names a website means that one. Its name says nothing about the function.
    names = {w: f["website"] for f in offered for w in called(f)}
    meant = {names[w] for w in asked if w in names}
    asked = [w for w in asked if w not in names]
    if meant:
        offered = [f for f in offered if f["website"] in meant]
        if not asked:  # "Discord, please": nothing but the name asks to open it
            return ranked(request, asked, offered, most) or [
                f for f in offered if f["id"].endswith(".oeffnen")
            ]
        found = ranked(request, asked, offered, most)
        return found or [f for f in offered if f["website"] == OFFERS]  # "offers for a tablet"
    first = [f for f in offered if f["website"] in (UNNAMED, OFFERS)]
    rest = [f for f in offered if f["website"] in UNASKED]
    return ranked(request, asked, first, most) or ranked(request, asked, rest, most)


def menu(request: str = "") -> list[dict]:
    """Every website once with its functions, for a person to look through; with a request only
    what fits it, whatever heading it stands under."""
    offered = functions()
    if excludes_web(request, offered):
        return []
    if request.strip():
        asked = [w for w in dict.fromkeys(words(request))]
        names = {w for f in offered for w in called(f)}
        offered = named(request) or offered
        asked = [w for w in asked if w not in names]
        offered = ranked(request, asked, offered, len(offered)) if asked else named(request)
    sites = {}
    for f in offered:
        site = sites.setdefault(
            f["website"], {"name": f["seite"], "rubrik": f["rubrik"], "funktionen": []}
        )
        site["funktionen"].append({k: f[k] for k in ("titel", "wirkung", "geprueft")})
    return list(sites.values())


def ranked(request: str, asked: list[str], offered: list[dict], most: int) -> list[dict]:
    scores = [0.0] * len(offered)
    known = [weighed(entry) for entry in offered]
    for word in asked:
        hits = [max((alike(word, w) * n for w, n in own.items()), default=0) for own in known]
        if number := sum(h > 0 for h in hits):
            rare = math.log(1 + len(offered) / number)
            scores = [s + h * rare for s, h in zip(scores, hits, strict=True)]
    # A phrase whose words are all in the request says more than its words alone.
    said = re.findall(r"[a-z0-9]+", fold(request))
    for i, entry in enumerate(offered):
        for phrase in entry["worte"]["de"] + entry["worte"]["en"]:
            parts = re.findall(r"[a-z0-9]+", fold(phrase))
            if len(parts) > 1 and all(any(alike(p, w) >= 0.8 for w in said) for p in parts):
                scores[i] += 2
    best = max(scores, default=0)
    if best < 0.8:
        return []
    order = sorted(range(len(offered)), key=lambda i: -scores[i])
    return [offered[i] for i in order[:most] if scores[i] >= best * 0.5]


# These names also occur in requests on installations predating the site packs.
# Only loaded Atlas entries supply functions. Never manufacture a card from a name.
_MARKETS = {"ebay", "quoka", "reverb", "aliexpress", "alibaba"}


def selection(request):
    by_name = {name: name for name in _MARKETS}
    for entry in functions():
        for word in called(entry):
            by_name[word] = entry["website"]
    sites = {}
    rest = []
    for word in words(request):
        if word in by_name:
            sites.setdefault(by_name[word], None)
        else:
            rest.append(word)
    if len(sites) > 1:
        sites.pop("angebote", None)
    return list(sites), rest


def excludes_web(request, offered):
    asked = set(words(request))
    if asked & {"threaddesk", "4allpass", "tollgate", "finder", "appkarte"}:
        return True
    if asked & {"agenten", "agents", "einzelworker", "worker", "agent"} and asked & {
        "arbeiten",
        "arbeitet",
        "working",
        "aktiv",
        "active",
        "laufen",
        "status",
    }:
        return True
    markets = asked & _MARKETS
    return bool(markets and not any(f["website"] in markets for f in offered))
