"""Load the bundled Logic skill and derive a searchable catalogue from Markdown."""

from __future__ import annotations

import re
import unicodedata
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
_CARD_LINK = re.compile(r"\]\(cards/([a-z0-9-]+)\.md\)")
_URL = re.compile(r"\]\((https?://[^\s)]+)\)")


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
    result["collection"] = collection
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


def _score(card: dict, query: str, terms: set[str]) -> int:
    focus = _normalize(" ".join(card[key] for key in ("title", "goal", "keywords")))
    supporting = _normalize(
        " ".join(
            card[key]
            for key in (
                "genres",
                "instruments",
                "reference",
                "evidence",
                "logic_application",
            )
        )
    )
    if f" {query} " in f" {focus} ":
        return 100 + len(terms)
    direct = terms.intersection(focus.split())
    other = terms.intersection(supporting.split()) - direct
    return 3 * len(direct) + len(other)


def lookup(
    query: str = "",
    card_id: str = "",
    *,
    limit: int = 8,
    include_user: bool = False,
) -> dict:
    """Discover the skill, retrieve one card or search with ranked, compact results."""
    if query and card_id:
        raise ValueError("query und card_id sind alternative Eingaben")
    if not query.strip() and not card_id:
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
    normalized = _normalize(query)
    terms = set(normalized.split()) - {"und", "oder", "mit", "vom", "ans", "fur", "in"}
    ranked = (
        sorted(
            ((_score(card, normalized, terms), card) for card in cards),
            key=lambda hit: (-hit[0], hit[1]["id"]),
        )
        if normalized
        else []
    )
    fields = ("id", "title", "goal", "reference", "sources", "status", "collection")
    results = [{key: card[key] for key in fields} for score, card in ranked if score]
    return {"query": query, "total": len(results), "results": results[: max(1, min(limit, 30))]}
