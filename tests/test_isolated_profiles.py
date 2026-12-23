"""Only generated EML, PCM and menu fixtures. No desktop or account access."""

import plistlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kirabridge.app_controls import __main__ as cli
from kirabridge.app_controls import isolated, mail
from kirabridge.app_controls.profiles import CATALOG, MAIL, MUSIC
from kirabridge.app_controls.resolver import Unresolved


def strings(root, locale, **labels):
    path = root / (locale + ".lproj") / "MainMenu.strings"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(plistlib.dumps({k + ".title": v for k, v in labels.items()}))


@pytest.mark.parametrize("profile", [MAIL, MUSIC])
@pytest.mark.asyncio
async def test_new_catalog_routes_never_connect_to_daemon(profile, tmp_path, monkeypatch):
    client = Mock(side_effect=AssertionError("unexpected daemon access"))
    monkeypatch.setattr(cli, "MCPClientPool", client)
    monkeypatch.setattr(isolated, "APPLICATIONS", tmp_path)
    name, uti = isolated.TYPES[profile]
    contents = tmp_path / name / "Contents"
    contents.mkdir(parents=True)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": profile.bundle,
                "CFBundleShortVersionString": "99",
                "CFBundleVersion": "100",
                "CFBundleDocumentTypes": [
                    {"CFBundleTypeRole": "Viewer", "LSItemContentTypes": [uti]}
                ],
            }
        )
    )
    if profile == MUSIC:
        strings(contents / "Resources", "de", new="Equalizer")
        strings(contents / "Resources", "fr", new="Égaliseur")
        strings(contents / "Resources", "it", new="Equalizzatore")
    seen = []

    async def handler(p, path, app, t):
        assert (p, app, t) == (profile, contents.parent, uti)
        assert path.is_file()
        if p == MAIL:
            assert b"@example.invalid" in path.read_bytes()
            assert b"text/plain" in path.read_bytes()
        else:
            assert isolated.wav_duration(path) == 3
        seen.append(path)

    monkeypatch.setattr(isolated, "check_handler", handler)
    entry = CATALOG["mail" if profile == MAIL else "music"]
    assert entry == (profile,)
    result = await cli.run(SimpleNamespace(profile=entry[0], locale="it"))
    assert not result["live_ui"] and not result["reference_build"]
    assert result["registered_handler"]
    if profile == MAIL:
        assert result["status"] == "adapter_checked"
        assert result["adapter"] == dict(source="synthetic_ax", subject="matched", body="matched")
    else:
        assert result["status"] == "resources_checked"
        assert result["menu_key"] == "new.title" and result["label"] == "Equalizzatore"
    assert len(seen) == 1 and not seen[0].parent.exists()
    client.assert_not_called()


@pytest.mark.parametrize("change", ["missing", "truncated", "replaced"])
def test_message_body_remains_independent(tmp_path, change):
    file = tmp_path / "test.eml"
    expected = mail.make_message(file)
    first, second = mail.simulated_window(file), mail.simulated_window(file)
    if change == "missing":
        second.pop()
    elif change == "truncated":
        second[-1]["value_eof"] = False
    else:
        second[-1]["element_token"] = "replacement"
    result = mail.check_message(iter([first, second]).__next__, expected)
    assert result["subject"] == "matched" and result["body"] == "unconfirmed"


@pytest.mark.parametrize(
    "case,reason",
    [("wrong", "header_mismatch"), ("duplicate", "ambiguous"), ("body", "body_mismatch")],
)
def test_mail_never_infers_header_from_window_title(tmp_path, case, reason):
    path = tmp_path / "sample.eml"
    expected = mail.make_message(path)
    rows = mail.simulated_window(path)
    if case == "wrong":
        rows[2]["value"] = "different"
    elif case == "duplicate":
        rows.append(dict(rows[2], element_token="second"))
    else:
        rows[-1]["value"] += "extra"
    with pytest.raises(Unresolved, match=reason):
        mail.subject_observation(rows, expected)


@pytest.mark.parametrize(
    "case,reason",
    [
        ("multiple", "ambiguous"),
        ("conflict", "ambiguous"),
        ("unknown", "not_found"),
        ("missing", "missing_locale"),
        ("single", "insufficient_anchors"),
    ],
)
def test_equalizer_requires_consistent_localizations(tmp_path, case, reason):
    strings(tmp_path, "de", a="Equalizer")
    if case == "multiple":
        strings(tmp_path, "fr", a="Égaliseur", b="Égaliseur")
    elif case == "conflict":
        strings(tmp_path, "fr", b="Égaliseur")
    elif case == "unknown":
        strings(tmp_path, "fr", a="Inventé")
    elif case == "missing":
        strings(tmp_path, "fr", a="Égaliseur")
    with pytest.raises(Unresolved, match=reason):
        isolated.equalizer(tmp_path, "it")
