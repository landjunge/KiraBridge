"""New catalog bindings only. No desktop access or shortcut execution."""

import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kirabridge.app_controls import shortcuts
from kirabridge.app_controls.media import duration, wav_duration
from kirabridge.app_controls.profiles import QUICKTIME
from kirabridge.app_controls.resolver import Resolver, Unresolved

UID = "12345678-ABCD-EFAB-1234-1234567890AB"


def test_qr_uses_exact_catalog_identifier_and_no_fuzzy_fallback():
    line = f"Make QR Code ({UID})"
    assert shortcuts.select_qr([line]) == (UID, "Make QR Code", "en")
    with pytest.raises(Unresolved, match="ambiguous"):
        shortcuts.select_qr([line, f"QR-Code erstellen ({UID})"])
    with pytest.raises(Unresolved, match="not_found"):
        shortcuts.select_qr([f"Make QR Code backup ({UID})"])


@pytest.mark.asyncio
async def test_catalog_changes_before_launch(monkeypatch):
    metadata = (UID, "Make QR Code", {})
    monkeypatch.setattr(
        shortcuts, "catalog", AsyncMock(side_effect=[metadata, ("other", *metadata[1:])])
    )
    monkeypatch.setattr(shortcuts, "dialog", AsyncMock())
    launch = AsyncMock()
    monkeypatch.setattr(shortcuts, "launch", launch)
    with pytest.raises(Unresolved, match="changed"):
        await shortcuts.run_qr(SimpleNamespace(run=True))
    launch.assert_not_called()


@pytest.mark.asyncio
async def test_failed_challenge_never_clicks_close_or_output(monkeypatch):
    dialog = AsyncMock(side_effect=[b"owner", b"", b"15\npng"])
    monkeypatch.setattr(shortcuts, "dialog", dialog)
    monkeypatch.setattr(shortcuts, "verify_qr", AsyncMock(side_effect=Unresolved("mismatch")))
    with pytest.raises(Unresolved, match="mismatch"):
        await shortcuts.preview("Make QR Code", "challenge", SimpleNamespace(returncode=None), True)
    assert [c.args[0] for c in dialog.await_args_list] == ["choose", "fill", "capture"]


@pytest.mark.asyncio
async def test_quicktime_different_build_and_translated_label(monkeypatch):
    ax = Resolver(None)
    app = dict(bundle_id=QUICKTIME.bundle, pid=11, started_at=33, app_path="/fixture")
    ax.read = AsyncMock(return_value={"eof": True, "applications": [app]})
    monkeypatch.setattr(
        "kirabridge.app_controls.resolver.version", lambda a: (a["bundle_id"], "11", "22")
    )
    await ax.bind(QUICKTIME)
    assert not ax.reference_build and ax.version == "11"
    ax.text = AsyncMock(return_value="01:02:03")
    field = dict(role="AXStaticText", description="Durée")
    other = dict(role="AXStaticText", description="Elapsed time")
    nodes = {"a": other, "b": field}
    _, evidence = await duration(ax, nodes, 3723)
    assert evidence["language"] == "fr"
    with pytest.raises(Unresolved, match="mismatch"):
        await duration(ax, nodes, 3724)
    with pytest.raises(Unresolved, match="ambiguous"):
        await duration(ax, {**nodes, "c": dict(field, description="Duration")}, 3723)


def test_pcm_reference_requires_complete_frames(tmp_path):
    path = tmp_path / "silence.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", ""))
        stream.writeframes(bytes(32000))
    assert wav_duration(path) == 2
    path.write_bytes(path.read_bytes()[:-2])
    with pytest.raises(Unresolved, match="incomplete"):
        wav_duration(path)
