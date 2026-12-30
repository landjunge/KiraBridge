"""Resolve named sites independently before ranking any browser function."""

import re

from . import finding
from .kleinanzeigen import Kleinanzeigen

# These are static references into the Atlas. They grant no right to navigate or click.
_HOSTS = {Kleinanzeigen.name: Kleinanzeigen().host}
_SYMBOL = re.compile(r"(?!.*\d{5})[a-z0-9][a-z0-9._-]{0,127}", re.ASCII | re.I)


def _references(entry):
    """Forward only the exported identifiers, never page values, URLs or screen geometry."""
    host = _HOSTS.get(entry["website"])
    refs = entry.get("masken")
    if not host or not isinstance(refs, list):
        return []
    result = []
    for ref in refs:
        if not isinstance(ref, dict) or ref.get("host") != host:
            return []
        version, sha, anchors = ref.get("version"), ref.get("sha256"), ref.get("anker")
        if not (
            type(version) is int
            and version >= 1
            and isinstance(sha, str)
            and re.fullmatch(r"[a-f0-9]{64}", sha)
            and isinstance(anchors, list)
            and len(anchors) >= 2
            and all(
                isinstance(s, str) and _SYMBOL.fullmatch(s)
                for s in (ref.get("zustand"), ref.get("karte"), *anchors)
            )
            and len(set(anchors)) == len(anchors)
        ):
            return []
        result.append(
            {
                "zustand": ref["zustand"],
                "karte": ref["karte"],
                "version": version,
                "sha256": sha,
                "anker": list(anchors),
                "host": host,
            }
        )
    return result


def sanitized(hit):
    entry = dict(hit)
    entry.pop("masken", None)
    if refs := _references(hit):
        entry["masken"] = refs
    return entry


def draft_steps(request, hit):
    """Constrain the local draft menu to a single intent. Keep the underlying card intact."""
    if hit["website"] != "kleinanzeigen" or hit["id"] != "entwurf.verwalten":
        return None
    text = finding.fold(request)
    if finding.negated(request):
        text = finding._NEGATIVE.split(text, 1)[0]
    operations = {
        "entwurf.aendern": r"\b(?:ander\w*|aender\w*|aktualisier\w*|change|update|edit)\b",
        "entwurf.loeschen": r"\b(?:losch\w*|loesch\w*|delete|remove)\b",
    }
    wanted = [step for step, pattern in operations.items() if re.search(pattern, text)]
    # Listing and reading are safe starting points for an ambiguous request.
    steps = ["entwurf.liste", "entwurf.lesen"]
    if len(wanted) == 1:
        steps.extend(wanted)
    return [step for step in steps if step in hit["ablauf"]]


def function_result(hit, *, request=None, exact=None):
    """Identical function and surface identity for single and multi-site answers."""
    result = {
        "website": hit["website"],
        "funktion": hit["id"],
        "titel": hit["titel"]["de"],
        "wirkung": hit["wirkung"],
        "ablauf": hit["ablauf"],
        "geprueft": hit["geprueft"],
        **({"hinweis": hit["hinweis"]} if "hinweis" in hit else {}),
    }
    from ..appcards import advice, card_state, runtime

    clean = sanitized(hit)
    result.update(advice.project(advice.read(advice.stamp(runtime.store())), entry=clean))
    if request is not None:
        from .cards import CARDS

        steps = draft_steps(request, hit)
        # A profile with a read title can also mention an optional action, e.g.
        # recording a new map. Never put that action into the read recipe.
        if hit["wirkung"] == "lesen":
            steps = [s for s in hit["ablauf"] if CARDS.get(s, {}).get("wirkung") == "lesen"]
            if exact in hit["ablauf"] and exact not in steps:
                steps = [exact]
            elif steps != hit["ablauf"]:
                result["separat"] = [
                    {"karte": s, "wirkung": CARDS[s]["wirkung"]}
                    for s in hit["ablauf"]
                    if s in CARDS and s not in steps
                ]
        if exact in CARDS and exact in hit["ablauf"]:
            steps = [exact]
        if steps is not None and (steps != hit["ablauf"] or exact in steps):
            result["ablauf"] = list(steps)
            effects = [CARDS[s]["wirkung"] for s in steps if s in CARDS]
            if effects and len(set(effects)) == 1 and effects[0] != hit["wirkung"]:
                result["wirkung_gesamt"] = hit["wirkung"]
                result["wirkung"] = effects[0]
            if "advice" in result:
                contract = result["advice"]["contract"]
                # Keep the original binding. Only show inputs and outcomes in the selection.
                selected = {**contract, "steps": list(steps), "steps_scope": "selection"}
                selected.pop("terms", None)
                if "step_contracts" in contract:
                    selected["step_contracts"] = [
                        spec for spec in contract["step_contracts"] if spec["id"] in steps
                    ]
                outcome = contract.get("result", {})
                if "outcomes" in outcome:
                    selected["result"] = {
                        **outcome,
                        "outcomes": {k: v for k, v in outcome["outcomes"].items() if k in steps},
                    }
                selected["effect"] = result["wirkung"]
                if result["wirkung"] == "lesen":
                    selected["side_effects"] = [
                        v for v in contract["side_effects"] if v != "may_change_local_records"
                    ]
                result["advice"]["contract"] = selected
                hints = result["advice"].pop("navigation_hints", {})
                visible = {k: [step for step in v if step in steps] for k, v in hints.items()}
                if any(visible.values()):
                    result["advice"]["navigation_hints"] = {k: v for k, v in visible.items() if v}
        result["card_state"] = card_state.website(result, CARDS)
    if "masken" in clean:
        result["masken"] = clean["masken"]
    return result


def unclear_negation():
    return {
        "karten": [],
        "genau": False,
        "hinweis": "Bitte die gewünschte Funktion für eine einzelne Website positiv benennen.",
    }


def grouped(request, registry, describe):
    """One result per requested site. Return None for the ordinary single-site path."""
    sites, rest = finding.selection(request)
    catalog = finding.functions()
    if not isinstance(catalog, finding.Catalog):
        catalog = finding.Catalog(catalog)
    # A missing product can be reported per site. It must not bypass host validation.
    if finding.excludes_web(request, catalog, allow_missing=True):
        return {"karten": [], "genau": False, "hinweis": "Bitte die App-Suche verwenden."}
    if not sites or (len(sites) == 1 and sites[0] in catalog.sites):
        return None
    # The per-site split drops grammatical context, including which product was negated.
    if finding.negated(request):
        return unclear_negation()
    functions, cards, missing, unresolved = [], {}, [], []
    choices = {}
    for site in sites:
        scope = catalog.sites.get(site)
        if not scope:
            missing.append(site)
            continue
        hits = catalog.rank(" ".join(rest), rest, scope, 2) if rest else []
        if len(hits) != 1:
            options = hits or [catalog[i] for i in sorted(scope)]
            choices[site] = [
                {"funktion": f["id"], "titel": f["titel"]["de"], "wirkung": f["wirkung"]}
                for f in options
                if all(name in registry for name in f["ablauf"])
            ]
            unresolved.append(site)
            continue
        hit = hits[0]
        selected = function_result(hit, request=request)
        if not all(name in registry for name in selected["ablauf"]):
            missing.append(site)
            continue
        functions.append(selected)
        for name in selected["ablauf"]:
            cards[name] = describe(name)
    return {
        "funktionen": functions,
        "karten": list(cards.values()),
        "genau": not missing and not unresolved,
        "nicht_verfuegbar": missing,
        "nicht_eindeutig": unresolved,
        **({"zur_wahl": choices} if choices else {}),
        "hinweis": "Pro Website nur die zugehörigen Karten verwenden. Bei fehlender Funktion "
        "keine andere Website einsetzen. Bei unklarem Wunsch nach der Funktion fragen.",
    }
