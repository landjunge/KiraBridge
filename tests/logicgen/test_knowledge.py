import pytest

from kirabridge.logicgen import knowledge, plugin_controls


def test_linked_controls_exist_in_the_control_cards():
    cards = knowledge.build_index()["cards"]
    assert len({card["title"] for card in cards}) == len(cards)
    linked = 0
    for card in cards:
        for link in card["controls"]:
            plugin = plugin_controls._plugin(link["plugin_id"])
            assert plugin, (card["id"], link["plugin_id"])
            known = {control["key"] for control in plugin["controls"]}
            assert not set(link["keys"]) - known, (card["id"], link["plugin_id"])
            linked += 1
    assert linked


@pytest.mark.parametrize(
    ("query", "card_id"),
    [
        ("breite Filmfläche Alchemy", "rezept-alchemy-va-filmflaeche"),
        ("Trance Bass", "rezept-trance-bass-sidechain"),
        ("Glas Pluck", "henke-fm-pluck-bass"),
        ("Reese Bass Massive X", "massive-x-reese"),
        ("Rumble Techno Kick", "genre-techno-rumble"),
        ("Psytrance Bass", "genre-psytrance-bass"),
        ("Drum and Bass Beat Ghost Notes", "genre-drum-and-bass-beat"),
        ("Wobble Bass Dubstep", "genre-dubstep-neuro"),
        ("pumpender Bass", "sidechain-kick-bass-pumpen"),
        ("Cinematic Hall", "logic-chromaverb-hall-send"),
        ("UK Garage", "genre-weitere-stile"),
        ("Delay in Hall Mike Senior", "praxis-delay-vor-hall"),
    ],
)
def test_researched_recipes_are_found(query, card_id):
    results = knowledge.lookup(query, limit=3)["results"]
    assert card_id in [result["id"] for result in results], [r["id"] for r in results]
