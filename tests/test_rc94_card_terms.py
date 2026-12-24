"""RC94: the two contract changes of App Atlas 1d55568. Copy into tests/."""

import pytest

from kirabridge.appcards import schema, status


def card(term="band 1", fmt="kb-appcard/2"):
    return {
        "format": fmt,
        "id": "macos.com.apple.music",
        "version": 1,
        "platform": "macos",
        "app": {"id": "com.apple.Music", "name": "Music"},
        "compat": {
            "builds": [{"version": "1", "build": "2"}],
            "archs": ["x86_64"],
            "locales": ["de"],
        },
        "layers": [],
        "origin": {"author": "test", "sources": ["test"]},
        "actions": [
            {
                "id": "get.eq-preset.band-1",
                "capability": "eq.band",
                "effect": "read",
                "title": "Band 1",
                "params": {"object": {"type": "app_object"}},
                "routes": [
                    {
                        "id": "jxa",
                        "kind": "apple_event",
                        "command": "get",
                        "class": "EQ preset",
                        "property": term,
                    }
                ],
            }
        ],
    }


@pytest.mark.parametrize("term", ["band 1", "band 10"])
def test_digits_are_allowed_after_the_first_letter(term):
    schema.validate(card(term))


@pytest.mark.parametrize("term", ["1 band", "band-1", "band_1", " band", "a" * 62])
def test_the_term_rule_stays_otherwise_unchanged(term):
    with pytest.raises(schema.CardError):
        schema.validate(card(term))


def test_one_passing_run_is_tested_once_and_never_more():
    subject = card()
    action = subject["actions"][0]
    route = action["routes"][0]
    host = {
        "platform": "macos",
        "app_id": "com.apple.Music",
        "arch": "x86_64",
        "locale": "de",
        "version": "1",
        "build": "2",
        "adapter": "library",
        "path": {"apple_event": "translation"},
    }
    receipt = {
        "format": "kb-receipt/1",
        "mode": "native",
        "digest": schema.action_digest(subject, action, route),
        "host": {"build": "2", "arch": "x86_64", "locale": "de"},
        "adapter": {"sha256": "library"},
        "path": "translation",
        "cases": dict.fromkeys(status.REQUIRED, "pass"),
        "variants": 1,
        "runs": 1,
        "passed": 1,
    }

    def state(trusted=False, **changes):
        value = [{**receipt, **changes}]
        return status.route_status(subject, action, route, value, host, trusted=trusted)

    assert state() == state(trusted=True) == "tested_once"
    assert state(runs=5, passed=5, variants=3) == "reported"
    assert state(passed=0) == state(variants=0) == "unverified"
    order = status.ORDER.index
    assert order("unverified") < order("tested_once") < order("reported")
