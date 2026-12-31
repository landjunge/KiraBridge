"""Finds a function of a website from an everyday sentence, German or English.

The functions and their words come from the App Atlas (`sites/*.json`, made there with
`appatlas web export`). A rare word counts more than one that many functions share."""

import json
import math
import os
import re
from collections import defaultdict
from functools import lru_cache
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


def functions(folder: Path = FOLDER, *, root=None) -> list[dict]:
    """Reuse the index until a site export is added, replaced, changed or removed."""
    stamps = []
    try:
        with os.scandir(folder) as files:
            for file in files:
                if file.name.endswith(".json") and file.is_file():
                    try:
                        stat = file.stat()
                    except OSError:
                        continue
                    stamps.append(
                        (
                            file.path,
                            stat.st_dev,
                            stat.st_ino,
                            stat.st_ctime_ns,
                            stat.st_mtime_ns,
                            stat.st_size,
                        )
                    )
    except FileNotFoundError:
        return []
    from ..appcards import advice, runtime

    return _load(tuple(sorted(stamps)), advice.stamp(root if root is not None else runtime.store()))


@lru_cache(maxsize=4)
def _load(stamps, version=None):
    from .site_selection import sanitized

    found = []
    for name, *_ in stamps:
        path = Path(name)
        try:
            site = json.loads(path.read_text("utf-8"))
            entries = [
                {
                    **f,
                    "website": site["website"],
                    "seite": site["name"],
                    "rubrik": site.get("rubrik"),
                }
                for f in site["funktionen"]
            ]
            if any(
                not isinstance(f["id"], str)
                or not isinstance(f.get("ablauf", []), list)
                or not all(isinstance(step, str) for step in f.get("ablauf", []))
                or not isinstance(f["website"], str)
                or not isinstance(f["seite"], str)
                or not isinstance(f["wirkung"], str)
                or any(
                    not isinstance(f["titel"][lang], str)
                    or not isinstance(f["worte"][lang], list)
                    or not all(isinstance(w, str) for w in f["worte"][lang])
                    for lang in ("de", "en")
                )
                for f in entries
            ):
                continue
            found.extend(sanitized(entry) for entry in entries)
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            continue
    from ..appcards import advice

    return Catalog(found, changes=advice.read(version))


functions.cache_clear = _load.cache_clear


def _joined(text):
    return SPLIT.sub(lambda name: re.sub(r"\W", "", name[0]), fold(text))


def words(text: str) -> list[str]:
    text = _joined(text)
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


# These names also occur on installations predating the site packs.
_KNOWN = {"ebay", "quoka", "reverb", "aliexpress", "alibaba"} | {
    p.stem for p in FOLDER.glob("*.json")
}
# Declared Atlas origins. Brand similarity alone is not a host binding.
_HOSTS = set(
    """
discord.com aliexpress.com amazon.de openrouter.ai rebuy.de youtube.com alibaba.com
lapstore.de ebay.de reverb.com backmarket.de github.com quoka.de facebook.com
telegram.org reddit.com buyzoxs.de tiktok.com suno.com kleinanzeigen.de instagram.com
refurbed.de linkedin.com
""".split()
)


def _known_host(name):
    name = name.casefold()
    return name in _HOSTS or any(name.endswith("." + host) for host in _HOSTS)


_DOMAIN = re.compile(
    r"(?<![\w.-])(?:[a-z0-9-]+\.)+"
    r"(?:com|org|net|de|eu|co|io|gg|ai|app|invalid|test|example)(?![\w-]|\.[\w-])",
    re.I,
)
_QUALIFIED = re.compile(
    r"(?<![\w.-])(?:[a-z0-9-]+\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]+)(?![\w-]|\.[\w-])", re.I
)
_NEGATIVE = re.compile(
    r"\b(?:nicht|nichts|nie|niemals|ohne|kein(?:e|en|em|er|es)?|not|never|no|without|"
    r"don['’]?t|do\s+not|leave (?:the )?(?:publishing|posting|sending|submission) to me|"
    r"i(?:['’]ll| will) (?:publish|post|send|submit) (?:it )?myself|"
    r"(?:ver(?:o|oe)ffentlich\w*|abschicken|senden|posten) (?:mach\w* |ubernehm\w* |werde )?ich "
    r"(?:selbst|selber))\b"
)
_PREPARE = re.compile(
    r"\b(?:ausf(?:u|ue)ll\w*|eintrag\w*|formular|vorbereit\w*|f(?:u|ue)ll\w*|"
    r"bereite\w*|fertig\w*|ready|pre[ -]?fill\w*|vor(?:aus|be)gef(?:u|ue)ll\w*|"
    r"vorbef(?:u|ue)ll\w*|eingabefeld|textfeld|nachrichtenfeld|message box|input field|"
    r"entw(?:urf|erf\w*|irf)|verfass\w*|schreib\w*|fill|draft|prepare|compose|write|form)\b"
)
_PUBLISH = re.compile(
    r"\b(?:ver(?:o|oe)ffentlich\w*|aufgeben|ab(?:zu)?schick\w*|einreichen|"
    r"online|senden|submit\w*|submission|post\w*|publish\w*|send\w*)\b"
)
# Website names in a qualified GitHub owner/repository are data, not another requested product.
_REPOSITORY = re.compile(r"(?<![\w/])[\w.-]+/[\w.-]+(?![\w/])")
_TARGET = re.compile(r"\b(?:on|at|via|auf|bei)\s+([a-z][a-z0-9-]{2,})\b", re.I)
_SHOP = re.compile(r"(?:bazaar|basar|market(?:place)?|markt|shop|store|handel)$", re.I)
_RETURNS = re.compile(
    r"\b(?:returns?|returning|refunds?|ruck(?:gab|send|schick|tritt)\w*|"
    r"zur(?:u|ue)ck(?:geb|schick|send|bring)\w*|widerruf\w*|retournier\w*)\b"
)
_TIME = re.compile(
    r"\b(?:how long|how (?:many|much)|until when|deadline|window|time|period|policy|"
    r"wie (?:lang\w*|viel\w*)|bis wann|tage\w*|wochen|frist|kann ich|darf ich)\b"
)


def negated(text: str) -> bool:
    return bool(_NEGATIVE.search(fold(text)))


_CONTROLS = frozenset(
    "bedienelemente schaltflachen schaltflaechen knopfe knoepfe kennungen buttons controls".split()
)
_VISIBLE = frozenset(
    "sichtbare sichtbaren sichtbar bedienbar anklickbar klickbar visible clickable enabled".split()
)
_CONTROL_TERMS = (
    _CONTROLS
    | _VISIBLE
    | frozenset(
        "auf zeige zeig mir bitte alle die der welche sind bei im in mit ihren jetzt aktuell hier "
        "lesen sehen browser seite webseite schablone kleinanzeigen show me all the page which "
        "are on this list current here please".split()
    )
)


def controls_request(text: str) -> bool:
    """A read-only request for controls in the current page, not a site's action."""
    if negated(text) or _QUALIFIED.search(text):
        return False
    terms = set(re.findall(r"\w+", fold(text)))
    return bool(terms & _CONTROLS and terms & _VISIBLE and terms <= _CONTROL_TERMS)


def _draft_action(text):
    """Distinguish a saved local draft from a form and from a published listing."""
    if not re.search(r"\b(?:(?:anzeigen?|inserat[s]?)?entw(?:urf[s]?|urfe[n]?)|drafts?)\b", text):
        return None
    if re.search(r"\b(?:vorschau|preview)\b", text):
        return "entwurf.vorschau"
    if _PUBLISH.search(text) or re.search(
        r"\b(?:formular|form|ausfull\w*|fill|chat|nachricht|message|reply)\b", text
    ):
        return None
    if re.search(r"\b(?:welche|welchen|welcher|which|what)\b", text) and re.search(
        r"\b(?:habe|liegen|vorhanden|have|saved|available)\b", text
    ):
        return "entwurf.verwalten"
    if re.search(
        r"\b(?:ander\w*|aktualisier\w*|losch\w*|an(?:sehen|zeigen)|zeig\w*|lies|liste\w*|"
        r"delete|remove|update|change|edit|show|list|read|view)\b",
        text,
    ):
        return "entwurf.verwalten"
    return None


def _terms(request):
    if "." in request:
        # Keep a domain together. A website in a subdomain does not authorize another host.
        request = _DOMAIN.sub(lambda m: m[0].split(".")[-2], request)
    if "/" in request and "github" in words(request):
        request = _REPOSITORY.sub(" ", request)
    terms = list(dict.fromkeys(words(request)))
    # A subreddit names its parent service. Keep the noun as a clue to the requested page.
    if {"subreddit", "subreddits"}.intersection(terms) and not _KNOWN.intersection(terms):
        terms.append("reddit")
    return terms


def _intent(text, said):
    """Translate contextual paraphrases into concepts present in the cards' DE/EN vocabulary."""
    if re.search(r"\b(?:betriebsstorung(?:en)?|dienstausfall|service outage)\b", text) and not (
        re.search(
            r"\b(?:issues?|bugs?|tickets?|meld\w*|report\w*|creat\w*|erstell\w*|such\w*|search\w*)\b",
            text,
        )
    ):
        return "lesen", ("storung", "outage")
    returning = (
        _RETURNS.search(text)
        or ("back" in said and said & {"send", "ship", "mail", "sending", "shipping"})
        or ("zuruck" in said and said & {"schicken", "senden", "geben", "schicke", "sende"})
    )
    if returning and (_TIME.search(text) or any(t.endswith("frist") for t in said)):
        return "lesen", ("ruckgabefrist",)
    if _PREPARE.search(text) and not said & {"reply", "answer", "comment", "kommentar", "antwort"}:
        # Preparing a post or filling a conversation's input is more specific than
        # drafting arbitrary text or just opening the page.
        if said & {"post", "beitrag", "thread"}:
            return "bedienen", ("vorbereiten", "beitrag")
        if said & {"issue", "bug", "ticket", "fehlerbericht"}:
            return "bedienen", ("vorbereiten", "issue")
        if said & {"chat", "nachricht", "message"} and said & {
            "chat",
            "feld",
            "eingabefeld",
            "textfeld",
            "nachrichtenfeld",
            "prefilled",
            "filled",
        }:
            return "bedienen", ("vorbereiten", "chat")
    return None


def _phrase(parts, said):
    """Match distinct words. OpenRouter alone does not say 'open OpenRouter'."""
    unused = said.copy()
    for part in sorted(parts, key=len, reverse=True):
        if part in unused:
            unused.remove(part)
        else:
            match = next((w for w in sorted(unused) if alike(w, part) >= 0.8), None)
            if match is None:
                return False
            unused.remove(match)
    return True


def _anchors(entry):
    """Only symbolic identifiers. Never index names, geometry, form text or URLs."""
    if not isinstance(entry.get("masken"), list):
        return
    for mask in entry.get("masken", ()):
        anchors = mask.get("anker") if isinstance(mask, dict) else None
        if not isinstance(anchors, list):
            continue
        for anchor in anchors:
            if isinstance(anchor, str) and re.fullmatch(r"[a-z0-9._-]{1,120}", anchor):
                yield from (w for w in words(anchor) if len(w) >= 4)


class Catalog(list):
    """One immutable-by-convention set of postings per version of the website catalog."""

    def __init__(self, offered, *, changes=None):
        super().__init__(offered)
        self.names = {}
        self.sites = defaultdict(set)
        self.steps = defaultdict(list)
        self.postings = defaultdict(list)
        self.phrases = defaultdict(list)
        self.anchors = []
        self.prefix = defaultdict(set)
        self.grams = defaultdict(set)
        for i, entry in enumerate(self):
            self.sites[entry.get("website", "")].add(i)
            for step in dict.fromkeys(entry.get("ablauf", [])):
                self.steps[step].append(i)
            for name in called(entry):
                self.names[name] = entry["website"]
            weights = weighed(entry)
            if changes:
                from ..appcards import advice

                key = entry["website"] + "/" + entry["id"]
                for term in advice.enrich(changes, key, entry=entry):
                    for word in words(term):
                        weights.setdefault(word, 0.8)
            for w, weight in weights.items():
                self.postings[w].append((i, weight))
            for phrase in entry["worte"]["de"] + entry["worte"]["en"]:
                parts = re.findall(r"[a-z0-9]+", fold(phrase))
                if len(parts) > 1:
                    # An exact or stem match for the longest word is necessary for the phrase.
                    self.phrases[max(parts, key=len)].append((i, parts))
            self.anchors.append(set(_anchors(entry)))
        for w in self.postings.keys() | self.phrases.keys():
            self.prefix[w[:4]].add(w)
            # Compound words match in either direction. A shared six-gram is necessary.
            for j in range(len(w) - 5):
                self.grams[w[j : j + 6]].add(w)

    def candidates(self, word):
        possible = set(self.prefix.get(word[:4], ()))
        for j in range(len(word) - 5):
            possible.update(self.grams.get(word[j : j + 6], ()))
        return possible

    def requested(self, asked):
        sites = {self.names[w] for w in asked if w in self.names}
        if len(sites) > 1:
            sites.discard(OFFERS)
        return sites

    def subset(self, sites):
        return set().union(*(self.sites.get(name, ()) for name in sites))

    def spelling(self, word):
        # German ASCII input, e.g. loeschen. Keep canonical English terms like "blue".
        if word not in self.postings and word not in self.phrases:
            plain = word.replace("ae", "a").replace("oe", "o").replace("ue", "u")
            if plain in self.postings or plain in self.phrases:
                return plain
        return word

    def rank(self, request, asked, scope, most):
        if not scope or most <= 0:
            return []
        totals = defaultdict(float)
        for word in dict.fromkeys(map(self.spelling, asked)):
            hits = {}
            for known in self.candidates(word):
                if not (quality := alike(word, known)):
                    continue
                for i, weight in self.postings.get(known, ()):
                    if i in scope:
                        if quality == 1 and len(word) >= 6:
                            # A precise long word is stronger than an incidental shared stem.
                            hits[i] = max(hits.get(i, 0), 1.45 * weight)
                        else:
                            hits[i] = max(hits.get(i, 0), quality * weight)
            if hits:
                rare = math.log1p(len(scope) / len(hits))
                for i, hit in hits.items():
                    totals[i] += hit * rare
        text = _joined(request)
        said = set(map(self.spelling, re.findall(r"[a-z0-9]+", text)))
        stems = {
            w
            for term in said
            for w in self.prefix.get(term[:4], ())
            if w in self.phrases and alike(term, w) >= 0.8
        }
        for w in stems:
            for i, parts in self.phrases[w]:
                if i in scope and _phrase(parts, said):
                    totals[i] += 2
        sites = self.requested(said)
        if sites == {UNNAMED} and not negated(request):
            draft = _draft_action(text)
            if draft:
                return [
                    self[i]
                    for i in sorted(scope)
                    if self[i]["id"] == draft and self[i]["wirkung"] in {"bedienen", "schreiben"}
                ][:most]
        # "TEST" in a search term or title isn't an instruction to start an auction.
        if sites == {"ebay"} and not negated(request):
            title = said & {"titelentwurf", "beschreibungstext"} or (
                said & {"titel", "title", "beschreibung", "description"} and _PREPARE.search(text)
            )
            search = said & {"such", "suche", "suchen", "find", "finde", "search"}
            if bool(title) != bool(search):
                selected = "ebay.text" if title else "ebay.suchen"
                return [
                    self[i]
                    for i in sorted(scope)
                    if self[i]["id"] == selected and self[i]["wirkung"] == "bedienen"
                ][:most]
        # A simulation and an actual auction are different requests, despite shared words.
        if said & {
            "simulate",
            "simulation",
            "simulieren",
            "trial",
            "ub",
            "uben",
            "testauktion",
            "biettraining",
            "gebotstraining",
            "ubung",
            "ubungsauktion",
            "practice",
            "practise",
        } or (said & {"test", "testen"} and said & {"bid", "gebot", "auktion", "auction"}):
            for i in self.sites.get("ebay", set()).intersection(scope):
                if not (said & {"ebay", "bid", "gebot", "auktion", "auction"}):
                    continue
                if self[i]["id"] == "ebay.uebung":
                    totals[i] += 8
                elif self[i]["id"] == "ebay.gebot":
                    totals.pop(i, None)
        # A reply can mention pickup without requesting a reservation. Distinguish
        # model lookup from a price table and subscription questions from purchases.
        if len(self.requested(said)) == 1 and not negated(request):
            selected = None
            if (
                said & {"antworte", "antworten", "reply", "respond"}
                and said
                & {"interessentin", "interessenten", "anfrage", "nachricht", "buyer", "message"}
                and not _PREPARE.search(text)
            ):
                selected = "nachrichten.antworten"
            elif said & {"search", "find", "suche", "suchen"} and said & {"models", "modelle"}:
                selected = "openrouter.suchen"
            elif said & {"paid", "subscription", "kostenpflichtig", "abo"} and said & {
                "features",
                "funktionen",
                "require",
                "requires",
                "erfordern",
                "benotigen",
            }:
                selected = "suno.grenzen"
            if selected:
                for i in scope:
                    if self[i]["id"] == selected:
                        totals[i] += 12
        if intent := _intent(text, said):
            effect, keys = intent
            # Intersect actual catalog postings inside this site. Questions about terms
            # must not become purchases or sends. A draft cannot authorize publication.
            matches = set.intersection(
                *(
                    {
                        i
                        for i, _ in self.postings.get(key, ())
                        if i in scope and self[i]["wirkung"] == effect
                    }
                    for key in keys
                )
            )
            if matches:
                totals = {i: totals.get(i, 0) + 2 for i in sorted(matches)}
            elif not self.requested(_terms(request)):
                return []
            else:
                totals = {
                    i: s for i, s in totals.items() if self[i]["wirkung"] in {"lesen", effect}
                }
        if (
            self.requested(said) == {UNNAMED}
            and any(t.endswith(("anzeige", "inserat")) for t in said)
            and said & {"preis", "titel", "beschreibung", "price", "title", "description"}
            and said & {"andere", "andern", "setze", "setz", "change", "set", "aktualisiere"}
        ):
            for i in totals:
                if self[i]["id"] == "anzeigen.bearbeiten":
                    totals[i] += 12
        if negated(request):
            return self.safe_choices(request, scope, totals, most)
        best = max(totals.values(), default=0)
        if best < 0.8:
            return []
        eligible = [i for i in totals if totals[i] >= best * 0.5]
        # An anchor breaks near ties only after the normal evidence threshold was met.
        eligible.sort(key=lambda i: (-totals[i] - (0.12 if self.anchors[i] & said else 0), i))
        return [self[i] for i in eligible[:most]]

    def safe_choices(self, request, scope, totals, most):
        """A negated verb must never turn into a positive instruction by dropping fillers."""
        text = fold(request)
        before, after = _NEGATIVE.split(text, 1)
        # "without publishing: fill the form" and "fill it, don't publish" have the
        # same positive clause. German also puts "nicht" after the opposed verb.
        positive = before
        if self.requested(_terms(request)) == {UNNAMED} and re.match(
            r"\s*(?:ver(?:o|oe)ffentlichen|publish)(?:\s+it)?[.! ]*$", after
        ):
            draft = _draft_action(positive)
            if draft:
                return [
                    self[i]
                    for i in sorted(scope)
                    if self[i]["id"] == draft and self[i]["wirkung"] in {"bedienen", "schreiben"}
                ][:most]
        if not _PREPARE.search(before) and _PUBLISH.search(after):
            clauses = re.split(r"[:,;]|\b(?:sondern|instead)\b", after, maxsplit=1)
            if len(clauses) == 2 and _PUBLISH.search(clauses[0]):
                positive = clauses[1]
        preparing = (
            _PREPARE.search(positive)
            and not negated(positive)
            and _PUBLISH.search(text)
            and not re.match(r"\s*(?:aus|ein|ausfull\w*|vorbereit\w*|fill|draft|prepare)\b", after)
        )
        # An issue can describe a broken control ("button not responding").
        if re.search(r"\b(issue|bug|fehlerbericht)\b", positive) and (
            preparing or re.search(r"\b(reagiert|geht|funktioniert|working|responding)\b", text)
        ):
            return [
                self[i]
                for i in totals
                if self[i]["id"] == "github.entwurf"
                and self[i]["wirkung"] == "bedienen"
                and totals[i] >= 0.8
            ][:most]
        if preparing:
            # Only known preview/draft paths. A similar title must never admit a send step.
            stated = self.requested(_terms(request))
            if not stated and re.search(
                r"\b(?:anzeige|inserat|formular|ad|listing|form)\b", positive
            ):
                stated = {UNNAMED}
            choices = [
                i
                for i in scope
                if self[i]["website"] in stated
                and self[i]["wirkung"] == "bedienen"
                and (
                    (self[i]["website"] == UNNAMED and self[i]["id"] == "anzeige.ausfuellen")
                    or (i in totals and self[i]["id"].endswith((".text", ".entwurf", ".nachricht")))
                )
            ]
            return [self[i] for i in sorted(choices, key=lambda i: (-totals.get(i, 0), i))[:most]]
        if re.search(r"\b(?:vorschau|preview)\b", before):
            return [self[i] for i in totals if self[i]["id"] == "entwurf.vorschau"][:most]
        if re.search(r"\b(?:lesen|lies|zeige?|read|show)\b", before):
            # Evidence for a read must belong to the positive clause. "Show no
            # messages" has no such clause. German also negates a preceding verb.
            if not re.search(r"[,;:]\s*(?:(?:aber|but)\s+)?$", before):
                return []
            terms = [t for t in _terms(before) if t not in self.names]
            if not terms:
                return []
            return [f for f in self.rank(before, terms, scope, most) if f["wirkung"] == "lesen"]
        # "Discord geht nicht" and "GitHub not loading" describe outages.
        if re.search(
            r"\b(?:funktioniert|geht|ladt|gestort|storung|kaputt|verbindet|"
            r"outage|working|loading|online|erreichbar|down)\b",
            text,
        ):
            stated = self.requested(_terms(request))
            return [
                self[i]
                for i in sorted(scope)
                if self[i]["id"].endswith(".stand")
                and self[i]["wirkung"] == "lesen"
                and self[i]["website"] in stated
            ][:most]
        return []


def _index(offered):
    return offered if isinstance(offered, Catalog) else Catalog(offered)


def for_step(step: str) -> list[dict]:
    """All profile bindings, even when the natural-language ranker omits a literal step."""
    catalog = _index(functions())
    return [catalog[i] for i in catalog.steps.get(step, ())]


def named(request: str) -> list[dict]:
    """All functions of exactly the websites a request names."""
    catalog = _index(functions())
    return [catalog[i] for i in sorted(catalog.subset(catalog.requested(_terms(request))))]


def find(request: str, offered: list[dict] | None = None, most: int = 3) -> list[dict]:
    """The functions that fit, best first. Empty when no word of the request is known."""
    catalog = _index(functions() if offered is None else offered)
    terms = _terms(request)
    if most <= 0 or _excluded(request, terms, catalog):
        return []
    meant = catalog.requested(terms)
    asked = [w for w in terms if w not in catalog.names]
    if meant:
        scope = catalog.subset(meant)
        found = catalog.rank(request, asked, scope, most)
        if found or negated(request):
            return found
        if not asked:
            return [catalog[i] for i in sorted(scope) if catalog[i]["id"].endswith(".oeffnen")][
                :most
            ]
        return [catalog[i] for i in sorted(scope) if catalog[i]["website"] == OFFERS][:most]
    first = catalog.subset((UNNAMED, OFFERS))
    return catalog.rank(request, asked, first, most) or catalog.rank(
        request, asked, catalog.subset(UNASKED), most
    )


def menu(request: str = "") -> list[dict]:
    """Every website once with its functions, limited to matching ones for a query."""
    catalog = _index(functions())
    terms = _terms(request)
    if _excluded(request, terms, catalog):
        return []
    offered = catalog
    if request.strip():
        sites = catalog.requested(terms)
        asked = [w for w in terms if w not in catalog.names]
        scope = catalog.subset(sites) if sites else range(len(catalog))
        offered = (
            catalog.rank(request, asked, scope, len(scope))
            if asked or negated(request)
            else ([catalog[i] for i in sorted(scope)] if sites else [])
        )
    result = {}
    for entry in offered:
        site = result.setdefault(
            entry["website"], {"name": entry["seite"], "rubrik": entry["rubrik"], "funktionen": []}
        )
        site["funktionen"].append({k: entry[k] for k in ("titel", "wirkung", "geprueft")})
    return list(result.values())


def ranked(request: str, asked: list[str], offered: list[dict], most: int) -> list[dict]:
    return _index(offered).rank(request, asked, range(len(offered)), most)


def selection(request):
    catalog = _index(functions())
    sites = {}
    rest = []
    for word in _terms(request):
        if word in catalog.names or word in _KNOWN:
            sites.setdefault(catalog.names.get(word, word), None)
        else:
            rest.append(word)
    if len(sites) > 1:
        sites.pop(OFFERS, None)
    return list(sites), rest


def excludes_web(request, offered, *, allow_missing=False):
    return _excluded(request, _terms(request), _index(offered), allow_missing=allow_missing)


def _excluded(request, terms, catalog, *, allow_missing=False):
    asked = set(terms)
    # "down" can mean an outage or removing a listing. Never presume the latter
    # for an unnamed or unknown provider.
    if not catalog.requested(asked) and (
        asked & {"ausfall", "outage", "offline", "stoerung", "storung"}
        or "down" in asked
        and asked & {"cloud", "service", "server", "platform"}
    ):
        return True
    # Also catch brand names under a foreign suffix. A dotted filename or
    # symbolic card ID by itself is not a request to visit a different website.
    if "." in request and any(
        not _known_host(name) and set(name.casefold().split(".")) & (catalog.names.keys() | _KNOWN)
        for name in _QUALIFIED.findall(request)
    ):
        return True
    if "." in request and any(
        not _known_host(name)
        or (not allow_missing and name.casefold().split(".")[-2] not in catalog.names)
        for name in _DOMAIN.findall(request)
    ):
        return True
    # An unrecognised brand in a site position is not a request for the default shops.
    # Plain nouns (e.g. "auf Nachrichten antworten") need no website.
    if not catalog.requested(asked) - {OFFERS} and any(
        _SHOP.search(target) or re.search(r"[a-z][A-Z]", target)
        for target in _TARGET.findall(request)
    ):
        return True
    if asked & {
        "website",
        "webseite",
        "portal",
        "webportal",
        "internetseite",
        "plattform",
        "webshop",
        "outlet",
    } and not catalog.requested(asked):
        return True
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
    return not allow_missing and bool((asked & _KNOWN) - catalog.sites.keys())
