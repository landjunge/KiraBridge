"""Contract checks with fixture data only. No UI, app service or permission calls."""

import json
import unittest
from unittest.mock import patch

import checks
import run


class Pilot(unittest.TestCase):
    def setUp(self):
        self.raw = (run.HERE / "cards.json").read_bytes()
        self.cards = run.cards(self.raw)
        self.catalog = json.loads(run.CATALOG.read_bytes())

    def test_only_reviewed_cards(self):
        for extra in (
            {"script": "example"},
            {"action": "custom"},
            {"target": "unapproved"},
            {"mac": {"status": "am Mac bestätigt"}},
        ):
            doc = json.loads(self.raw)
            doc["cards"][0].update(extra)
            with self.assertRaises(ValueError):
                run.cards(json.dumps(doc).encode())

    def test_result_contract(self):
        for card in self.cards:
            with self.subTest(action=card["action"]):
                result = run.evaluate(card, self.catalog)
                self.assertEqual(result["mac"]["status"], "blockiert")
                self.assertEqual(result["mac"]["attempts"], 0)
                self.assertIsNone(result["mac"]["observed"])
                self.assertEqual(result["synthetic"]["status"], "synthetisch geprüft")
                self.assertEqual(result["synthetic"]["observed"], card["expected"])
                self.assertTrue(all(result["synthetic"]["checks"].values()))
                if card["action"] == "notes.find":
                    self.assertEqual(result["synthetic"]["details"]["skipped"], 3)
                    self.assertEqual(set(result["synthetic"]["observed"]), {"title", "modified"})

    def test_wrong_expected_result_fails_independently(self):
        for card in self.cards:
            wrong = run.evaluate({**card, "expected": {"success": True}}, self.catalog)
            self.assertEqual(wrong["synthetic"]["status"], "fehlgeschlagen")
            self.assertFalse(wrong["synthetic"]["checks"]["exact_result"])

    def test_missing_metadata_is_not_app_evidence(self):
        with patch.object(run, "metadata", side_effect=FileNotFoundError):
            result = run.evaluate(self.cards[0], self.catalog)
        self.assertEqual(result["discovery"]["status"], "blockiert")
        self.assertEqual(result["synthetic"]["status"], "synthetisch geprüft")

    def test_empty_and_failure_are_distinct(self):
        for error, reason in [
            (TimeoutError, "Zeitüberschreitung"),
            (PermissionError, "Zugriff verweigert"),
            (ConnectionError, "offline"),
        ]:
            with patch.object(checks, "search", side_effect=error):
                result = run.evaluate(self.cards[1], self.catalog)
            self.assertEqual(result["synthetic"]["status"], "blockiert")
            self.assertEqual(result["synthetic"]["reason"], reason)

    def test_forbidden_notes_not_read(self):
        def forbidden(_):
            self.fail("protected content accessed")

        scope = self.cards[1]["input"]
        row = dict(account="test", folder="A", locked=False, shared=False, id="x")
        notes = [
            {**row, **change}
            for change in (
                dict(locked=True),
                dict(shared=True),
                dict(shared=None),
                dict(folder="B"),
                dict(account="unknown"),
            )
        ]
        self.assertEqual(checks.search(scope, notes, forbidden), ("empty", 3))

    def test_no_external_file_input(self):
        with self.assertRaises(ValueError):
            checks.finder({"target": "unapproved"})

    def test_calendar_requires_zone_and_scope(self):
        params = self.cards[2]["input"]
        self.assertEqual(
            checks.next_event({**params, "calendar": None}, []), "calendar_unconfirmed"
        )
        with self.assertRaises(ValueError):
            checks.next_event({**params, "at": "2027-01-12T10:00:00"}, [])
