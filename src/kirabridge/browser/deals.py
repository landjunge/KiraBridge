"""Bargains without scraping. The site's own saved searches ("Suchaufträge") find new ads and send
them by mail; here those finds are taken in, freed of doubles, compared with prices and judged.

Reading the site's result pages every few minutes would be automated collecting, which its terms
forbid without written consent.
"""

import html
import re
import statistics

from .store import Refused, euros, fold

LINK = re.compile(
    r"(https?://[^\s\"'<>]*?/s-anzeige/[^\s\"'<>?#]*?/(\d{5,})[^\s\"'<>?#]*)(?:[?#][^\s\"'<>]*)?"
)
PRICE = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{2})?\s*(?:€|EUR)(\s*VB)?", re.IGNORECASE)
RISKS = {
    "defekt": r"\bdefekt|bastler|ersatzteil|funktioniert nicht",
    "Gesuch": r"^(suche|gesucht)\b|\bich suche\b",
    "nur Zubehör": r"^(hülle|verpackung|ovp|ladekabel|zubehör)\b|nur (ovp|verpackung|karton)",
    "Zahlung im Voraus": r"vorkasse|freunde (und|&) familie|western union|vorab überweis",
}


def parse(text: str) -> list[dict]:
    """The ads in a mail or a pasted text: number, address, title and price beside each link."""
    if re.search(r"<a\s", text, re.IGNORECASE):
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = re.sub(
            r"(?is)<a\s[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r"\n\1\n\2\n", text
        )
        text = html.unescape(re.sub(r"(?s)<[^>]+>", "\n", text))
    lines = [" ".join(t.split()) for t in text.splitlines() if t.strip()]
    marks = [(i, m) for i, line in enumerate(lines) for m in LINK.finditer(line)]
    found = {}
    for n, (i, m) in enumerate(marks):
        after = next((j for j, k in marks[n + 1 :] if k[2] != m[2]), len(lines))
        start = max((j for j, k in marks[:n] if k[2] != m[2]), default=-1)
        entry = found.setdefault(
            m[2], {"nummer": m[2], "adresse": m[1], "titel": "", "preis": None}
        )
        rest = [lines[i][: m.start()], lines[i][m.end() :], *lines[i + 1 : min(after, i + 6)]]
        if not any(r.strip() for r in rest) or not any(PRICE.search(r) for r in rest):
            rest += lines[max(start + 1, i - 2) : i] if n == 0 or start >= 0 else []
        for part in rest:
            part = part.strip(" -–|:•")
            if not part or LINK.search(part) or part.startswith("http"):
                continue
            if (p := PRICE.search(part)) and entry["preis"] is None:
                entry["preis"] = euros(p[1])
                entry["vb"] = bool(p[2])
                part = part.replace(p[0], "").strip(" -–|:•,")
            elif "verschenken" in part.casefold() and entry["preis"] is None:
                entry["preis"], part = 0, ""
            if not entry["titel"] and re.search(r"[A-Za-zÄÖÜäöü]{3}", part):
                entry["titel"] = part[:120]
    for number, entry in found.items():
        if not entry["titel"]:  # the address holds the title too
            slug = re.search(r"/s-anzeige/([^/]+)/" + number, entry["adresse"])
            entry["titel"] = slug[1].replace("-", " ") if slug else ""
    return list(found.values())


def same_thing(a: dict, b: dict) -> bool:
    """The same offer put in again under a new number: same words and nearly the same price."""
    x, y = (set(re.findall(r"\w{2,}", fold(e["titel"]))) for e in (a, b))
    if not x or not y or len(x & y) / len(x | y) < 0.8:
        return False
    if a["preis"] is None or b["preis"] is None:
        return a["preis"] == b["preis"]
    return abs(a["preis"] - b["preis"]) <= 0.05 * max(a["preis"], b["preis"], 1)


def market(search: dict, finds: list[dict]) -> dict:
    """The usual price: from prices the person gave, else from the finds of this search."""
    given = [v["preis"] for v in search.get("vergleiche", [])]
    source, prices = "vergleiche", given
    if len(given) < 3:
        source = "treffer"
        prices = given + [f["preis"] for f in finds if f["preis"] and not f.get("risiken")]
    if search.get("marktpreis"):
        return {"preis": search["marktpreis"], "grundlage": "vorgegeben", "anzahl": 1}
    if len(prices) < 3:
        return {"preis": None, "grundlage": "zu wenige Preise", "anzahl": len(prices)}
    middle = statistics.median(prices)
    usable = [p for p in prices if middle / 3 <= p <= middle * 3]
    return {"preis": round(statistics.median(usable)), "grundlage": source, "anzahl": len(usable)}


def risks(entry: dict) -> list[str]:
    return [name for name, rule in RISKS.items() if re.search(rule, entry["titel"], re.IGNORECASE)]


def fits(search: dict, entry: dict) -> str | None:
    """None when it fits, else why not."""
    said = fold(entry["titel"])
    if hit := [w for w in search.get("ausschluss") or [] if fold(w) in said]:
        return f"ausgeschlossen: {hit[0]}"
    if entry["preis"] is not None:
        if search.get("preis_bis") and entry["preis"] > search["preis_bis"]:
            return "zu teuer"
        if search.get("preis_von") and entry["preis"] < search["preis_von"]:
            return "unter Mindestpreis"
    return None


def judge(entry: dict, usual: dict) -> dict:
    """How good the price is, with the reason beside it. Without a usual price no verdict."""
    if entry["preis"] is None or not usual["preis"]:
        return {
            "urteil": "offen",
            "warum": "kein Preis" if entry["preis"] is None else usual["grundlage"],
        }
    saved = round(100 * (1 - entry["preis"] / usual["preis"]))
    word = (
        "Schnäppchen"
        if saved >= 30
        else "günstig"
        if saved >= 12
        else "üblich"
        if saved >= -10
        else "teuer"
    )
    if entry.get("risiken"):
        word = "prüfen"
    elif saved >= 70:
        word = "auffällig billig, prüfen"
    return {
        "urteil": word,
        "ersparnis_prozent": saved,
        "ueblich": usual["preis"],
        "warum": f"Mittel aus {usual['anzahl']} Preisen ({usual['grundlage']})",
    }


def take(search: dict, known: list[dict], text: str) -> dict:
    """{neu, doppelt, passt_nicht}: what of a mail is new for this search."""
    entries = parse(text)
    if not entries:
        raise Refused("keine_anzeigen", "In dem Text steht kein Link zu einer Anzeige.")
    result = {"neu": [], "doppelt": [], "passt_nicht": []}
    seen = {f["nummer"]: f for f in known}
    for entry in entries:
        entry["risiken"] = risks(entry)
        if (old := seen.get(entry["nummer"])) and old["preis"] == entry["preis"]:
            result["doppelt"].append({**entry, "wie": old["nummer"]})
        elif old:
            result["neu"].append({**entry, "vorher": old["preis"]})
        elif why := fits(search, entry):
            result["passt_nicht"].append({**entry, "grund": why})
        elif twin := next((f for f in [*known, *result["neu"]] if same_thing(f, entry)), None):
            result["doppelt"].append({**entry, "wie": twin["nummer"]})
        else:
            result["neu"].append(entry)
    return result
