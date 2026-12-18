"""Gemeinsamer Fake-Katalog für Plan-/CLI-Tests (Vertrag des Katalogmoduls)."""

from __future__ import annotations

HORN_CST = (
    "/Library/Application Support/Logic/Channel Strip Settings/Instrument/"
    "10 Orchestral/02 Brass/French Horn Section Legato.cst"
)
CLAR_CST = (
    "/Library/Application Support/Logic/Channel Strip Settings/Instrument/"
    "10 Orchestral/01 Woodwinds/Clarinet Legato.cst"
)


class FakeCatalog:
    def __init__(self, entries=None):
        self.entries = {e["id"]: e for e in (entries or default_entries())}
        self.search_calls = []

    def get(self, catalog_id):
        return self.entries.get(catalog_id)

    def resolve_path(self, path):
        return next((e for e in self.entries.values() if e.get("path") == path), None)

    def search(self, query, kind=None, family=None, limit=20):
        self.search_calls.append(query)
        words = query.lower().split()
        hits = [
            e
            for e in self.entries.values()
            if any(w in e["name"].lower() for w in words)
            and (kind is None or e["kind"] == kind)
            and (family is None or e.get("family") == family)
        ]
        return hits[:limit]


def default_entries():
    return [
        {
            "id": "cst:instrument/orchestral/brass/french-horn-section-legato",
            "kind": "cst",
            "name": "French Horn Section Legato",
            "path": HORN_CST,
            "family": "brass",
            "articulation": "legato",
            "key_range": [34, 77],
            "instrument": {
                "name": "Sampler",
                "manufacturer": "Apple",
                "au_type": "aumu",
                "au_subtype": "EXS2",
            },
            "preset_refs": ["French Horns Legato.exs"],
            "samples": [
                {"path": "/x/FH_C3.wav", "exists": True},
                {"path": "/x/FH_G3.wav", "exists": False},
            ],
            "missing": [],
            "status": {
                "found": True,
                "resolved": True,
                "loaded_in_logic": None,
                "audible_verified": None,
            },
        },
        {
            "id": "cst:instrument/orchestral/woodwinds/clarinet-legato",
            "kind": "cst",
            "name": "Clarinet Legato",
            "path": CLAR_CST,
            "family": "woodwinds",
            "articulation": "legato",
            "key_range": [50, 94],
            "samples": [{"path": "/x/CL_D4.wav", "exists": True}],
            "missing": [],
            "status": {
                "found": True,
                "resolved": True,
                "loaded_in_logic": False,
                "audible_verified": False,
            },
        },
        {
            "id": "cst:clarinet-staccato",
            "kind": "cst",
            "name": "Clarinet Staccato",
            "path": "/x/Clarinet Staccato.cst",
            "family": "woodwinds",
            "samples": [],
            "missing": [],
        },
    ]
