"""Resolve named sites independently before ranking any browser function."""

from . import finding


def grouped(request, registry, describe):
    """One result per requested site. Return None for the ordinary single-site path."""
    sites, rest = finding.selection(request)
    if not sites and finding.excludes_web(request, finding.functions()):
        return {"karten": [], "genau": False, "hinweis": "Bitte die App-Suche verwenden."}
    if not sites:
        return None
    catalog = finding.functions()
    present = {entry["website"] for entry in catalog}
    if len(sites) == 1 and sites[0] in present:
        return None
    functions, cards, missing, unresolved = [], {}, [], []
    choices = {}
    for site in sites:
        options = [f for f in catalog if f["website"] == site]
        if not options:
            missing.append(site)
            continue
        hits = finding.ranked(" ".join(rest), rest, options, 2) if rest else []
        if len(hits) != 1:
            choices[site] = [
                {"funktion": f["id"], "titel": f["titel"]["de"], "wirkung": f["wirkung"]}
                for f in hits or options
                if all(name in registry for name in f["ablauf"])
            ]
            unresolved.append(site)
            continue
        hit = hits[0]
        if not all(name in registry for name in hit["ablauf"]):
            missing.append(site)
            continue
        functions.append(
            {
                "website": site,
                "funktion": hit["id"],
                "titel": hit["titel"]["de"],
                "wirkung": hit["wirkung"],
                "ablauf": hit["ablauf"],
                "geprueft": hit["geprueft"],
                **({"hinweis": hit["hinweis"]} if "hinweis" in hit else {}),
            }
        )
        for name in hit["ablauf"]:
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
