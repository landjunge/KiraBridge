"""Load the bundled Logic skill and derive a searchable catalogue from Markdown."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from importlib.resources import files
from importlib.resources.abc import Traversable

from kirabridge.paths import data_dir

_FIELDS = {
    "ID": "id",
    "Klangziel": "goal",
    "Genres": "genres",
    "Instrumente": "instruments",
    "Referenz": "reference",
    "Quellenbeleg": "evidence",
    "Logic-Umsetzung": "logic_application",
    "Hörkriterium": "listening_criterion",
    "Prüfstatus": "status",
    "Suchbegriffe": "keywords",
}
_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_CONTROL = re.compile(r"^- (logic:[a-z0-9-]+): (\S.*)$", re.MULTILINE)
_CARD_LINK = re.compile(r"\]\(cards/([a-z0-9-]+)\.md\)")
_URL = re.compile(r"\]\((https?://[^\s)]+)\)")

_CATEGORIES = ("Komposition", "Mixing", "Mastering")
_ENTRY = """# Logic Pro: passende Klangkarte finden

Wähle nach Ziel: **Komposition** (Musik gestalten), **Mixing** (Spuren bearbeiten),
**Mastering** (Stereomix und Export prüfen). Suche kurz nach dem Ziel mit
`logic_knowledge(query="Gesang fiept", limit=3)` und lade danach die passende
Karte mit `logic_knowledge(card_id="…")`. Nur für die komplette Übersicht:
`logic_knowledge(full=True)`.

Belegtes Handbuchwissen ist keine Bestätigung der Logic-Steuerung oder Hörprobe.
Nachschlagen ändert kein Projekt.
"""
_STOP_WORDS = frozenset(
    """
    aber als am an ans auch auf aus bei bis das dass dein deine dem den der des
    die dies diese durch ein eine einem einen einer er es fur habe haben ich ihr
    im in ist kann kein keine man mein meine mir mit nach nicht noch nur oder
    ob sich sie so soll sind um und vom von vor wann was welche welcher wenn
    wie wir wo zu zum zur
""".split()
)

# Each group is an OR clause. All groups in a rule must match on word boundaries.
# Rules resolve clear symptom/intention pairs; ordinary queries still use ranking.
_INTENTS = (
    (
        "workflow-bounce-abnahme-wav-mp3",
        (
            r"mp3|wav|bounce|export|exportdatei|render",
            r"endet|ende|abrupt|abgeschnitten|abgeschnittene|ausklang|hallfahne|gegenhoren|abnahme",
        ),
    ),
    (
        "audio-reparatur-einzelnes-fiepen",
        (
            r"knacks\w*|knack\w*|klick\w*|pfiff\w*|quietschen|quietsch\w*",
            r"stelle\w*|einmal(?:ig)?|einzeln\w*|kurz\w*|lokal\w*|punktuell\w*",
        ),
    ),
    (
        "mix-gain-staging-plugin-pegel",
        (
            r"\w*kompressor\w*|compression|kompression",
            r"fruh|packt|zupackt|eingangspegel|zu stark|zu viel|zu heiss",
        ),
    ),
    (
        "workflow-mix-check-referenz-mono",
        (
            r"mono",
            r"verschwindet|verschluckt|fehlt|bricht|dunner|weg|zusammen",
        ),
    ),
    (
        "eq-resonanzsuche-sweep",
        (
            r"fiep\w*|pfeif\w*|klingel\w*|resonanz\w*",
            r"gesang\w*|vocal\w*|stimm\w*|gitarre\w*|aufnahme\w*|spur\w*",
        ),
    ),
    (
        "senior-zischlaute-selektiv",
        (
            r"gesang\w*|vocal\w*|stimm\w*",
            r"scharf\w*|zischel\w*|zischlaut\w*|ess\s+laut\w*",
        ),
    ),
)
_INTENT_PATTERNS = tuple(
    (card_id, tuple(re.compile(r"(?<!\w)(?:" + group + r")(?!\w)") for group in groups))
    for card_id, groups in _INTENTS
)


def _resources() -> Traversable:
    return files("kirabridge.logicgen").joinpath("knowledge")


def _parse(card: Traversable, collection: str) -> dict:
    markdown = card.read_text(encoding="utf-8").strip()
    title, *sections = re.split(r"^## (.+)\s*$", markdown, flags=re.MULTILINE)
    text = dict(zip(sections[::2], (part.strip() for part in sections[1::2]), strict=True))
    missing = [field for field in _FIELDS if not text.get(field)]
    slug = card.name.removesuffix(".md")
    if (
        missing
        or not title.startswith("# ")
        or not _ID.fullmatch(slug)
        or text.get("ID") != slug
        or not _URL.search(text.get("Referenz", ""))
    ):
        raise ValueError(f"Ungültige Klangkarte {card.name}; Pflichtfelder: {', '.join(missing)}")
    result = {key: text[heading] for heading, key in _FIELDS.items()}
    result["title"] = title.strip().removeprefix("# ")
    result["sources"] = _URL.findall(result["reference"])
    # Optional: parameter keys of the existing control cards (logic_plugin_controls).
    result["controls"] = [
        {"plugin_id": plugin, "keys": [key.strip() for key in keys.split(",")]}
        for plugin, keys in _CONTROL.findall(text.get("Reglerkarten", ""))
    ]
    result["collection"] = collection
    # The required references and evidence section describe a technique, not a
    # verified runtime binding. User-authored assertions do not grant verification.
    result["verification"] = {
        "documentation": "documented" if collection == "bundled" else "unknown",
        "logic_control": "not_verified",
        "listening": "not_verified",
    }
    if collection == "user":
        result["id"] = f"user:{slug}"
    return result


def build_index(*, include_user: bool = False) -> dict:
    """Derive JSON-ready records directly from the overview and linked cards."""
    root = _resources()
    overview = root.joinpath("README.md").read_text(encoding="utf-8")
    slugs = _CARD_LINK.findall(overview)
    if not slugs or len(slugs) != len(set(slugs)):
        raise ValueError("Klangwissen-Übersicht benötigt eindeutige Kartenlinks")
    cards = [_parse(root.joinpath("cards", f"{slug}.md"), "bundled") for slug in slugs]
    if include_user:
        user_cards = data_dir() / "logicgen" / "cards"
        cards.extend(_parse(path, "user") for path in sorted(user_cards.glob("*.md")))
    return {"schema_version": 1, "cards": cards}


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    folded = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", folded))


def _term_fields(card: dict) -> tuple[str, str, str]:
    strong = _normalize(" ".join(card[key] for key in ("id", "title", "keywords")))
    goal = _normalize(card["goal"])
    support = _normalize(" ".join(card[key] for key in ("instruments", "logic_application")))
    return strong, goal, support


def _matches(cards: list[dict], query: str) -> list[dict]:
    terms = set(query.split()) - _STOP_WORDS
    if not terms:
        return []

    resolved = next(
        (
            card_id
            for card_id, patterns in _INTENT_PATTERNS
            if all(p.search(query) for p in patterns)
        ),
        None,
    )
    fields = [(_term_fields(card), card) for card in cards]
    counts = Counter(
        word for parts, _ in fields for word in terms.intersection(" ".join(parts).split())
    )
    # Common words should not let a long workflow beat a title/symptom match.
    weights = {word: 1 + math.log((len(cards) + 1) / (counts[word] + 1)) for word in terms}
    ranked = []
    for (strong, goal, support), card in fields:
        direct = terms.intersection(strong.split())
        goal_hits = terms.intersection(goal.split()) - direct
        supporting = terms.intersection(support.split()) - direct - goal_hits
        exact = f" {query} " in f" {strong} "
        routed = card["id"] == resolved
        if not (routed or exact or direct or (len(goal_hits | supporting) >= min(2, len(terms)))):
            continue
        hits = direct | goal_hits | supporting
        # Once the symptom has been identified, a hit on only the instrument
        # name does not justify suggesting an unrelated card.
        if resolved and not routed and not exact and len(hits) < 2:
            continue
        if (
            not routed
            and not exact
            and len(terms) >= 3
            and len(hits) == 1
            and counts[next(iter(hits))] > 4
        ):
            continue
        score = (
            1000 * routed
            + 100 * exact
            + sum(weights[word] * 5 for word in sorted(direct))
            + sum(weights[word] * 2 for word in sorted(goal_hits))
            + sum(weights[word] for word in sorted(supporting))
        )
        ranked.append((score, card))
    ranked.sort(key=lambda hit: (-hit[0], hit[1]["id"]))
    return [card for _, card in ranked]


def lookup(
    query: str = "",
    card_id: str = "",
    *,
    limit: int = 8,
    include_user: bool = False,
    full: bool = False,
) -> dict:
    """Discover the skill, retrieve one card or search with ranked, compact results."""
    if query.strip() and card_id:
        raise ValueError("query und card_id sind alternative Eingaben")
    if full and (query.strip() or card_id):
        raise ValueError("full ist nur ohne query und card_id verfügbar")
    if not query.strip() and not card_id:
        if not full:
            return {"skill": "kira-logic", "markdown": _ENTRY, "categories": list(_CATEGORIES)}
        root = _resources()
        return {
            "skill": "kira-logic",
            "markdown": root.joinpath("SKILL.md").read_text(encoding="utf-8"),
            "overview": root.joinpath("README.md").read_text(encoding="utf-8"),
        }
    cards = build_index(include_user=include_user)["cards"]
    if card_id:
        card = next((entry for entry in cards if entry["id"] == card_id), None)
        if card is None:
            raise ValueError(f"Unbekannte Klangkarte: {card_id}")
        return card
    ranked = _matches(cards, _normalize(query))
    fields = (
        "id",
        "title",
        "goal",
        "reference",
        "sources",
        "status",
        "collection",
        "verification",
        "controls",
    )
    return {
        "query": query,
        "total": len(ranked),
        "results": [
            {key: card[key] for key in fields} for card in ranked[: max(1, min(limit, 30))]
        ],
    }
