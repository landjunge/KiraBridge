"""Offline WebKit workflows. Never treat these synthetic menus as production site evidence.

Only the inventories and menus enter the page. The caller supplies one target label
at a time to either the overlay/Window Service path or the separate Vision reader.
All fields in the expected records are literal acceptance values, not click logs.
"""

import json
from pathlib import Path

from appatlas import window_service

from kirabridge.browser import finding, surface


def _review(verb, caption):
    return [
        "Review your choices",
        {verb: caption, "Revise": "Edit the details", "Cancel": "Discard changes"},
    ]


_CLASSIFIEDS = {
    "site": "Kleinanzeigen",
    "menus": {
        "home": [
            "Seller dashboard",
            {"Listings": "Manage items", "Create": "New advertisement", "Inbox": "Buyer questions"},
        ],
        "listing": [
            "Your active ads",
            {
                "Bicycle": "City bike · EUR 240",
                "Keyboard": "Stage piano · EUR 450",
                "Tent": "Two people · EUR 80",
            },
        ],
        "manage": [
            "What should change?",
            {"Reserve": "Hold for a buyer", "Reprice": "Reduce asking price"},
        ],
        "until": [
            "Last day of the hold",
            {"Friday": "Two days", "Sunday": "Four days", "Monday": "Five days"},
        ],
        "markdown": [
            "Discount on the current price",
            {"Small": "5 percent", "Medium": "15 percent", "Large": "25 percent"},
        ],
        "confirm": _review("Confirm", "Update the listing"),
        "item": [
            "Select an inventory item",
            {
                "Guitar": "Acoustic · EUR 120",
                "Lamp": "Floor light · EUR 30",
                "Desk": "Oak · EUR 180",
            },
        ],
        "quality": [
            "Describe the condition",
            {
                "Unused": "In original packaging",
                "Used": "Working, shows wear",
                "Damaged": "Needs repair",
            },
        ],
        "price": [
            "Choose the asking price",
            {
                "Regular": "Full listed amount",
                "Quick": "20 percent off",
                "Premium": "10 percent extra",
            },
        ],
        "delivery": [
            "How can the buyer receive it?",
            {
                "Pickup": "Collect in person",
                "Shipping": "Parcel service",
                "Either": "Buyer chooses",
            },
        ],
        "conversation": [
            "Buyer conversations",
            {
                "Bicycle": "Can I collect it today?",
                "Keyboard": "Is the stand included?",
                "Tent": "Are the poles included?",
            },
        ],
        "reply": [
            "Choose a response",
            {"Yes": "Affirmative", "No": "Negative", "Later": "Need to check"},
        ],
        "tone": [
            "Choose a greeting",
            {"Friendly": "Warm and informal", "Formal": "Polite and concise"},
        ],
        "save": _review("Save", "Keep a private draft"),
    },
    "listings": {
        "Bicycle": {"price": 240, "status": "Active"},
        "Keyboard": {"price": 450, "status": "Active"},
        "Tent": {"price": 80, "status": "Active"},
    },
    "discounts": {"Small": 5, "Medium": 15, "Large": 25},
    "products": {"Guitar": "Acoustic guitar", "Desk": "Oak desk", "Lamp": "Floor lamp"},
    "prices": {
        "Guitar": {"Regular": 120, "Quick": 96, "Premium": 132},
        "Desk": {"Regular": 180, "Quick": 144, "Premium": 198},
        "Lamp": {"Regular": 30, "Quick": 24, "Premium": 33},
    },
    "inbox": {
        "Bicycle": {"ticket": "B-14", "question": "Can I collect it today?"},
        "Keyboard": {"ticket": "K-09", "question": "Is the stand included?"},
        "Tent": {"ticket": "T-11", "question": "Are the poles included?"},
    },
    "replies": {
        "Yes": "Yes, absolutely.",
        "No": "Unfortunately not.",
        "Later": "I will check and get back to you.",
    },
    "openings": {"Friendly": "Hi there!", "Formal": "Good afternoon."},
}

_EBAY = {
    "site": "eBay",
    "menus": {
        "home": [
            "Buyer workspace",
            {"Search": "Filter items for sale", "Practice": "Simulated bidding"},
        ],
        "category": [
            "Product group",
            {"Cameras": "Body and lens kits", "Consoles": "Game systems"},
        ],
        "condition": ["Item condition", {"Used": "Preowned", "New": "Factory sealed"}],
        "limit": [
            "Price ceiling",
            {"Starter": "EUR 100", "Standard": "EUR 250", "Flexible": "EUR 500"},
        ],
        "order": [
            "Rank the matching offers",
            {"Cheapest": "Price ascending", "Newest": "Most recent first"},
        ],
        "report": _review("Report", "Make a shortlist"),
        "auction": [
            "Choose a training lot",
            {"Tripod": "Carbon travel stand", "Lens": "Portrait prime", "Flash": "Studio strobe"},
        ],
        "budget": ["Maximum bid", {"Low": "EUR 50", "Medium": "EUR 90", "High": "EUR 150"}],
        "timing": [
            "Time before closing",
            {"Early": "30 seconds", "Late": "5 seconds", "Final": "1 second"},
        ],
        "simulate": _review("Simulate", "Run locally with a competing offer"),
    },
    "caps": {"Starter": 100, "Standard": 250, "Flexible": 500},
    "stock": [
        {"name": "Aster", "condition": "Used", "price": 220, "date": 6, "type": "Cameras"},
        {"name": "Comet", "condition": "Used", "price": 140, "date": 4, "type": "Cameras"},
        {"name": "Vela", "condition": "New", "price": 200, "date": 3, "type": "Cameras"},
        {"name": "Luna", "condition": "Used", "price": 350, "date": 7, "type": "Cameras"},
        {"name": "Pixel", "condition": "Used", "price": 90, "date": 8, "type": "Consoles"},
        {"name": "Cube", "condition": "New", "price": 190, "date": 2, "type": "Consoles"},
    ],
    "auctions": {
        "Tripod": {"rival": 73, "latency": 2},
        "Lens": {"rival": 125, "latency": 1},
        "Flash": {"rival": 40, "latency": 3},
    },
    "bids": {"Low": 50, "Medium": 90, "High": 150},
    "seconds": {"Early": 30, "Late": 5, "Final": 1},
}

_GITHUB = {
    "site": "GitHub",
    "menus": {
        "home": [
            "Repository workspace",
            {"Issues": "Draft a ticket", "Pulls": "Inspect proposed changes"},
        ],
        "repo": [
            "Select a repository",
            {"Atlas": "Offline map editor", "Bridge": "Desktop connector"},
        ],
        "template": [
            "What needs attention?",
            {
                "Import": "Parsing fails on UTF-8 data",
                "Layout": "Toolbar overlaps the title",
                "Export": "Empty PDF output",
            },
        ],
        "priority": [
            "Triage priority",
            {"Routine": "Normal queue", "Urgent": "Blocks a release", "Minor": "Cosmetic"},
        ],
        "save": _review("Save", "Keep an unpublished draft"),
        "status": [
            "Filter by lifecycle",
            {"Open": "Work in progress", "Closed": "Completed or declined"},
        ],
        "review": [
            "Approval filter",
            {
                "Pending": "Waiting for review",
                "Approved": "Ready to merge",
                "Everyone": "All reviewers",
            },
        ],
        "sort": ["Order by creation date", {"Oldest": "Ascending", "Newest": "Descending"}],
        "report": _review("Report", "Compile the matching changes"),
    },
    "repos": {"Atlas": "demo/atlas", "Bridge": "demo/bridge"},
    "templates": {
        "Import": {
            "title": "CSV import fails",
            "body": "Opening a UTF-8 file displays a parser error.",
        },
        "Layout": {"title": "Toolbar overlap", "body": "The title is unreadable in compact mode."},
        "Export": {
            "title": "PDF export is blank",
            "body": "Printing to PDF produces an empty page.",
        },
    },
    "pulls": [
        {
            "repo": "Bridge",
            "number": 45,
            "title": "Pagination",
            "status": "Open",
            "review": "Pending",
        },
        {"repo": "Atlas", "number": 12, "title": "Toolbar", "status": "Open", "review": "Pending"},
        {"repo": "Bridge", "number": 31, "title": "Retina", "status": "Open", "review": "Pending"},
        {
            "repo": "Bridge",
            "number": 25,
            "title": "Packaging",
            "status": "Closed",
            "review": "Pending",
        },
        {"repo": "Bridge", "number": 38, "title": "Locale", "status": "Open", "review": "Approved"},
    ],
}

_ROUTER = {
    "site": "OpenRouter",
    "menus": {
        "home": ["Local cost planner", {"Models": "Rate cards", "Estimate": "Price a request"}],
        "model": [
            "Sample rates per million tokens",
            {
                "Mini": "USD 1 input / 3 output",
                "Plus": "USD 2 input / 8 output",
                "Max": "USD 4 input / 12 output",
            },
        ],
        "input": [
            "Prompt size",
            {"Brief": "500 tokens", "Article": "2000 tokens", "Book": "50000 tokens"},
        ],
        "output": [
            "Completion size",
            {"Summary": "250 tokens", "Notes": "800 tokens", "Essay": "3000 tokens"},
        ],
        "estimate": _review("Calculate", "Compute in US dollars"),
    },
    "rates": {
        "Mini": {"input": 1, "output": 3},
        "Plus": {"input": 2, "output": 8},
        "Max": {"input": 4, "output": 12},
    },
    "tokens": {
        "Brief": 500,
        "Article": 2000,
        "Book": 50000,
        "Summary": 250,
        "Notes": 800,
        "Essay": 3000,
    },
}

_LAPSTORE = {
    "site": "LapStore",
    "menus": {
        "home": [
            "Refurbished laptops",
            {"Compare": "Find the lowest quote", "Stock": "Warehouse totals"},
        ],
        "brand": ["Manufacturer", {"Lenovo": "Think series", "Dell": "Latitude series"}],
        "memory": [
            "Minimum installed RAM",
            {"Basic": "8 GB", "Studio": "16 GB", "Expert": "32 GB"},
        ],
        "warranty": [
            "Warranty cover",
            {"Included": "One year · EUR 0", "Extended": "Two years · EUR 35"},
        ],
        "quote": _review("Quote", "Find the lowest total"),
    },
    "computers": [
        {"brand": "Lenovo", "model": "T490", "ram": 8, "price": 205},
        {"brand": "Lenovo", "model": "T14", "ram": 32, "price": 490},
        {"brand": "Lenovo", "model": "T495", "ram": 16, "price": 310},
        {"brand": "Dell", "model": "5420", "ram": 16, "price": 275},
        {"brand": "Dell", "model": "7440", "ram": 32, "price": 525},
    ],
    "ram": {"Basic": 8, "Studio": 16, "Expert": 32},
    "cover": {"Included": 0, "Extended": 35},
}


def _case(name, fixture, target, request, goal, states, labels, expected):
    site = fixture["site"].lower()
    return dict(
        id=name,
        fixture=fixture,
        site=site,
        targets=[site + "/" + target],
        query=request,
        goal=goal,
        states=states.split(),
        steps=labels.split(),
        expected=expected,
    )


CASES = [
    _case(
        "ad-draft",
        _CLASSIFIEDS,
        "anzeige.ausfuellen",
        "Kleinanzeigen Formular ausfüllen ohne zu veröffentlichen",
        "Save a draft for the used acoustic guitar at the quick-sale price, collection only.",
        "home item quality price delivery save",
        "Create Guitar Used Quick Pickup Save",
        dict(
            kind="Draft",
            title="Acoustic guitar",
            condition="Used",
            euros="96",
            delivery="Pickup",
            published="No",
        ),
    ),
    _case(
        "hold-piano",
        _CLASSIFIEDS,
        "anzeigen.reservieren",
        "Kleinanzeigen Anzeige reservieren",
        "Hold the existing keyboard listing for collection through Sunday.",
        "home listing manage until confirm",
        "Listings Keyboard Reserve Sunday Confirm",
        dict(item="Keyboard", price="450", status="Reserved", until="Sunday"),
    ),
    _case(
        "bike-discount",
        _CLASSIFIEDS,
        "anzeigen.bearbeiten",
        "Kleinanzeigen Preis senken",
        "Reduce the asking price on the bicycle by 15 percent and keep it active.",
        "home listing manage markdown confirm",
        "Listings Bicycle Reprice Medium Confirm",
        dict(item="Bicycle", price="204", status="Active"),
    ),
    _case(
        "buyer-reply",
        _CLASSIFIEDS,
        "nachrichten.antworten",
        "Kleinanzeigen auf Nachricht antworten",
        "Save a friendly affirmative reply about the tent poles. Leave it unsent.",
        "home conversation reply tone save",
        "Inbox Tent Yes Friendly Save",
        dict(
            kind="Reply", thread="T-11", item="Tent", text="Hi there! Yes, absolutely.", sent="No"
        ),
    ),
    _case(
        "camera-list",
        _EBAY,
        "ebay.suchen",
        "Suche auf eBay gebrauchte Kameras bis 250 Euro",
        "Report used cameras up to EUR 250, cheapest first.",
        "home category condition limit order report",
        "Search Cameras Used Standard Cheapest Report",
        dict(
            kind="Shortlist",
            category="Cameras",
            condition="Used",
            ceiling="250",
            count="2",
            offers="Comet 140, Aster 220",
        ),
    ),
    _case(
        "practice-bid",
        _EBAY,
        "ebay.uebung",
        "eBay Testauktion simulieren",
        "Simulate a EUR 90 maximum bid for the tripod five seconds before closing.",
        "home auction budget timing simulate",
        "Practice Tripod Medium Late Simulate",
        dict(kind="Simulation", lot="Tripod", limit="90", seconds="5", outcome="Won", price="74"),
    ),
    _case(
        "issue-draft",
        _GITHUB,
        "github.entwurf",
        "Neues Issue auf GitHub vorbereiten",
        "Draft an urgent issue for demo/atlas about the CSV import failure.",
        "home repo template priority save",
        "Issues Atlas Import Urgent Save",
        dict(
            kind="Issue",
            repository="demo/atlas",
            title="CSV import fails",
            body="Opening a UTF-8 file displays a parser error.",
            priority="Urgent",
            published="No",
        ),
    ),
    _case(
        "review-queue",
        _GITHUB,
        "github.lesen",
        "GitHub offene Pull Requests lesen",
        "List open demo/bridge pull requests awaiting review, oldest first.",
        "home repo status review sort report",
        "Pulls Bridge Open Pending Oldest Report",
        dict(
            kind="Pulls",
            repository="demo/bridge",
            status="Open",
            review="Pending",
            count="2",
            requests="#31 Retina, #45 Pagination",
        ),
    ),
    _case(
        "token-budget",
        _ROUTER,
        "openrouter.kosten",
        "Wie teuer sind Tokens bei OpenRouter?",
        "Estimate the Plus model charge for 2000 input tokens and 250 output tokens.",
        "home model input output estimate",
        "Estimate Plus Article Summary Calculate",
        dict(kind="Estimate", model="Plus", input="2000", output="250", usd="0.006000"),
    ),
    _case(
        "laptop-quote",
        _LAPSTORE,
        "lapstore.suchen",
        "Suche bei LapStore ein gebrauchtes Notebook",
        "Find the cheapest Lenovo laptop with at least 16 GB of RAM and two years of cover.",
        "home brand memory warranty quote",
        "Compare Lenovo Studio Extended Quote",
        dict(
            kind="Quote",
            model="T495",
            ram="16",
            base="310",
            warranty="Extended",
            fee="35",
            total="345",
        ),
    ),
]


def setup(panel, case, layout, atlas):
    """Start a completely new local store. Never navigate, inspect or pre-solve the page."""
    if layout not in (0, 1):
        raise ValueError("Unsupported local layout")
    site = case["site"]
    source = Path(atlas) / "sites" / site / "site.json"
    card = json.loads(source.read_text(encoding="utf-8"))
    targets = {card["id"] + "/" + f["id"] for f in card["funktionen"]}
    if case["fixture"]["site"].lower() != site or not set(case["targets"]) <= targets:
        raise RuntimeError("Unknown Atlas web target")
    # Symbolic fixture masks, never copied into the real site's catalog. They describe
    # every choice on a screen and carry no coordinates or preferred button.
    masks = {
        state: {
            "id": site + "." + state,
            "elemente": [
                {
                    "id": "knopf." + surface.slug(label),
                    "art": "knopf",
                    "name": label,
                    "html": state + "-" + label.lower(),
                }
                for label in options
            ],
        }
        for state, (_, options) in case["fixture"]["menus"].items()
    }
    if panel.request("reset", fixture=case["fixture"], layout=layout).get("ok") is not True:
        raise RuntimeError("Offline reset failed")
    return {"masks": masks, "site": site, "catalog": finding.functions(root=Path(atlas) / "dist")}


def point(panel, case, ctx, index):
    """Resolve the site function, match the whole live menu, then project its live control."""
    hits = finding.find(case["query"], offered=ctx["catalog"])
    if (
        not hits
        or hits[0]["website"] != ctx["site"]
        or (hits[0]["website"] + "/" + hits[0]["id"] not in case["targets"])
    ):
        raise RuntimeError("Wrong or missing website function")
    mask = ctx["masks"][case["states"][index]]
    before = panel.request("windows")
    snapshot = panel.request("dom")
    after = panel.request("windows")
    if before != after or len(before["windows"]) != 1:
        raise RuntimeError("Unstable fixture window")
    window = before["windows"][0]
    identity = dict(
        pid=panel.process.pid,
        window_id=window["window_id"],
        started=window["application_start"],
        app_id=window.get("owner_bundle_id"),
    )
    (x, y, w, h), _, unit = window_service.frame(identity, before)
    view = {**snapshot["view"], "zoom": 1}
    if (w, h) != (view["breite"], view["hoehe"]) or window.get("owner_active"):
        raise RuntimeError("Fixture size or activation changed")
    controls = surface.controls(snapshot["rows"], view, lambda _: "", lambda _: False)
    pairs = surface.pairs(mask, controls)
    if not (len(pairs) == len(mask["elemente"]) == len(controls)) or any(
        saved["html"] != live.get("html") or saved["name"] != live["name"] for saved, live in pairs
    ):
        raise RuntimeError("Unexpected workflow screen")
    targets = [live for _, live in pairs if live["name"] == case["steps"][index]]
    if len(targets) != 1:
        return None
    target = targets[0]
    if not any(
        r["kennung"] == target["kennung"] and r.get("menu") is True for r in snapshot["rows"]
    ):
        return None
    # The borderless view fills the window in points. Check the display and backing
    # conversion independently via the same Window Service as desktop actions.
    view["fenster"] = frame = {"x": x, "y": y, "breite": w, "hoehe": h}
    screen = surface.on_screen(view, frame)
    spot = surface.place(target, view, screen).get("bildschirm")
    if not spot:
        return None
    left, top, width, height = target["relativ"]
    rect = [x + left * w, y + top * h, width * w, height * h]
    observed = window_service.geometry(rect, before, after, unit)["center"]
    if any(abs(a - b) > 0.1 for a, b in zip(observed, spot, strict=True)):
        raise RuntimeError("Inconsistent WebKit projection")
    return spot


def click(panel, case, ctx, index, center):
    """Return the actual trusted DOM event label, even when it is the wrong one."""
    reply = panel.request("click", center=center)
    if reply.get("clicks") != 1 or reply.get("trusted") is not True:
        return None
    return reply.get("selected") or None


def result(panel, case, ctx):
    """Read the rendered record. An incomplete transaction has no receipt."""
    return panel.request("result")
