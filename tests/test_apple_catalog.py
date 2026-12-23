"""Catalog-only contract. Former profiles are data, never executed by these tests."""

import json
import plistlib
from dataclasses import replace
from unittest.mock import Mock

import httpx
import pytest

from kirabridge.app_controls import apple_catalog as catalog
from kirabridge.app_controls.apple_targets import lookup
from kirabridge.app_controls.inventory import Installed, inventory
from kirabridge.app_controls.resolver import Unresolved
from kirabridge.approval_console import ORIGIN, ApprovalConsole, signed_token


def package(path, bundle, kind="APPL"):
    info = path / "Contents" / "Info.plist"
    info.parent.mkdir(parents=True)
    info.write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": bundle,
                "CFBundlePackageType": kind,
                "CFBundleVersion": "3",
                "CFBundleShortVersionString": "1.0",
            }
        )
    )


def test_inventory_uses_metadata_skips_private_and_nested_bundles(tmp_path):
    package(tmp_path / "Third.app", "org.example.apple")
    package(tmp_path / "Third.app/Contents/Helper.app", "com.apple.nested")
    package(tmp_path / "Site.app", "com.apple.Safari.WebApp.123")
    package(tmp_path / "Utilities/Finder.app", "com.apple.finder", "FNDR")
    package(tmp_path / "Passwords.app", "com.apple.Passwords", "XPC!")
    package(tmp_path / "Broken.app", "com.apple.broken")
    (tmp_path / "Broken.app/Contents/Info.plist").write_bytes(b"bad")
    apps = inventory([tmp_path])
    assert {a.bundle for a in apps} == {"com.apple.finder", "com.apple.Passwords"}


def test_evidence_has_scope_and_blocks_different_build_or_duplicates(tmp_path):
    records = catalog.load_evidence()["profiles"]
    assert set(records) == set(catalog.PRIOR) | set(catalog.DEEP) | set(catalog.DOCUMENTS) | set(
        catalog.PROJECTS
    ) | set(catalog.TARGETS)
    for record in records.values():
        for item in record["actions"]:
            assert item["limit"] and item["title"]
            assert item["status"] in {"adapter", "live", "resources", "blocked"}
            if item["status"] != "blocked":
                assert item["language"] and item["evidence"]
    a = Installed("com.apple.finder", "Finder", "99", "999", tmp_path)
    row = catalog.overview([a])["apps"][0]
    assert row["blocker"] and all(i["status"] == "blocked" for i in row["actions"])
    assert all(not row["actions"] for row in catalog.overview([a, a])["apps"])


def test_same_words_need_context_and_second_language():
    data = {
        "de": {"menu": "Satellit", "prefs": "Satellit"},
        "fr": {"menu": "Satellite", "prefs": "Satellite"},
    }
    with pytest.raises(Unresolved, match="ambiguous"):
        lookup(data, "de", "Satellit")
    assert lookup(data, "de", "Satellit", "menu") == ("menu", "fr", "Satellite")
    with pytest.raises(Unresolved, match="translation"):
        lookup({"de": data["de"]}, "de", "Satellit", "menu")


def test_missing_document_and_broken_resource_do_not_stop_batch(monkeypatch, tmp_path):
    app = Installed("com.apple.iCal", "Kalender", "1", "1", tmp_path)
    apps = [app, replace(app, bundle="com.apple.Maps"), replace(app, bundle="com.apple.Chess")]
    monkeypatch.setattr(catalog, "probe_documents", Mock(side_effect=OSError()))
    monkeypatch.setattr(
        catalog,
        "single_probe",
        Mock(
            side_effect=[
                KeyError(),
                dict(status="resources", language="de", limit="sample", evidence="found"),
            ]
        ),
    )
    result = catalog.measure(apps)
    assert [result[a.bundle][0]["status"] for a in apps] == ["blocked", "blocked", "resources"]


@pytest.mark.asyncio
async def test_catalog_route_auth_and_no_execution(monkeypatch, tmp_path):
    app = Installed("com.apple.Preview", "Vorschau", "1", "3", tmp_path)
    scan = Mock(return_value=[app])
    monkeypatch.setattr(catalog, "inventory", scan)
    monkeypatch.setattr(catalog, "measure", Mock(side_effect=AssertionError()))
    key = "synthetic-key-" + "x" * 48
    console = ApprovalConsole(Mock(), key)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=console), base_url=ORIGIN) as c:
        url = "/api/apple-apps"
        assert (await c.get(url)).status_code == 401
        scan.assert_not_called()
        headers = {"Authorization": "Bearer " + signed_token(key, "session")}
        response = await c.get(url, headers=headers)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.json()["apps"][0]["bundle"] == app.bundle
        assert str(tmp_path) not in json.dumps(response.json())
        assert (await c.post(url, headers=headers)).status_code == 405
        scan.assert_called_once()
