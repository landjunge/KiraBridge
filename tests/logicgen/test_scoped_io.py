"""Connector paths are used only through authorized file descriptors."""

import os
import sys
from pathlib import Path

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.filesystem_manager import PathScope
from kirabridge.logicgen import plan, scoped_io

pytestmark = pytest.mark.skipif(os.name != "posix", reason="descriptor-relative IO")


def test_midi_symlink_rejected_at_scoped_open(tmp_path):
    root = tmp_path.resolve()
    scope = PathScope([str(root)])
    (root / "reference.mid").write_bytes(b"test")
    alias = root / "alias.mid"
    alias.symlink_to(root / "reference.mid")
    assert scoped_io.read_midi(scope, str(root / "reference.mid")) == b"test"
    with pytest.raises(BridgeError, match="regular file"):
        scoped_io.read_midi(scope, str(alias))


def test_scoped_plan_does_not_probe_uncataloged_preset(monkeypatch, tmp_path):
    source = tmp_path / "unknown.cst"
    exists = os.path.exists

    def guard(path):
        assert Path(path) != source
        return exists(path)

    monkeypatch.setattr(os.path, "exists", guard)
    value = {
        "schema": "kira.logicgen.plan",
        "schema_version": 1,
        "project": {"name": "Scoped", "tempo_bpm": 90, "time_signature": [4, 4]},
        "tracks": [
            {
                "id": "test",
                "name": "Test",
                "instrument": {"catalog_id": f"path:{source}"},
                "midi": {"regions": []},
            }
        ],
    }
    result = plan.validate_plan(value, check_files=False, midi_reader=lambda _: b"")
    assert result.ok


def test_seed_snapshot_refuses_link_and_output_inside_seed(tmp_path):
    root = tmp_path.resolve()
    seed = root / "seed.logicx"
    seed.mkdir()
    (seed / "nested").mkdir()
    (seed / "project").write_bytes(b"data")
    scope = PathScope([str(root)])
    with scope.directory(str(seed / "nested")) as parent:
        with pytest.raises(BridgeError, match="inside"):
            scoped_io.snapshot_seed(scope, str(seed), root / "forbidden", parent)
    with scope.directory(str(root)) as parent:
        scoped_io.snapshot_seed(scope, str(seed), root / "snapshot", parent)
        assert (root / "snapshot" / "project").read_bytes() == b"data"
        (seed / "alias").symlink_to(root)
        with pytest.raises(BridgeError, match="regular file"):
            scoped_io.snapshot_seed(scope, str(seed), root / "failed", parent)


@pytest.mark.skipif(sys.platform != "darwin", reason="exclusive macOS bundle publication")
def test_publish_uses_pinned_parent_and_preserves_existing_target(tmp_path):
    root = tmp_path.resolve()
    output = root / "output"
    output.mkdir()
    source = root / "source.logicx"
    source.mkdir()
    (source / "project").write_bytes(b"new")
    scope = PathScope([str(root)])
    with scope.directory(str(output)) as parent:
        output.rename(root / "moved")
        output.mkdir()
        (output / "target.logicx").mkdir()
        scoped_io.publish_bundle(source, parent, "target.logicx")
        assert list((output / "target.logicx").iterdir()) == []
        assert (root / "moved" / "target.logicx" / "project").read_bytes() == b"new"
        with pytest.raises(BridgeError, match="already exists"):
            scoped_io.publish_bundle(source, parent, "target.logicx")
    assert not list((root / "moved").glob(".logicgen-stage-*"))
