"""Adversarial CI gates; synthetic XML never counts as a remote integration run."""

import importlib.util
import json
import os
import py_compile
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from types import ModuleType

import pytest

SPEC = importlib.util.spec_from_file_location(
    "ci_remote_tests", Path(__file__).resolve().parents[1] / "scripts" / "ci_remote_tests.py"
)
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


@pytest.fixture
def report(tmp_path):
    root = ET.Element("testsuites")
    suite = ET.SubElement(
        root, "testsuite", name="remote-fresh", tests="2", skipped="0", errors="0", failures="0"
    )
    for module in gate.REMOTE_MODULES:
        ET.SubElement(suite, "testcase", classname=f"tests.{module}", name="executed")
    path = tmp_path / "pytest.xml"
    ET.ElementTree(root).write(path)
    return path, root, suite


def check(report, *, exit_code=0, started=0):
    path, root, _ = report
    ET.ElementTree(root).write(path)
    return gate.validate_junit(path, "remote-fresh", started, exit_code)


def test_positive_report_requires_both_real_module_counts(report):
    assert check(report) == {
        "cases": dict.fromkeys(gate.REMOTE_MODULES, 1),
        "total": 2,
        "skipped": 0,
        "errors": 0,
        "failures": 0,
    }


@pytest.mark.parametrize("tag", ["skipped", "failure", "error"])
def test_status_elements_cannot_hide_behind_zero_summary(report, tag):
    ET.SubElement(report[2][0], tag)
    with pytest.raises(gate.GateError, match="skips/errors/failures"):
        check(report)


@pytest.mark.parametrize("counter", ["skipped", "failures", "errors"])
def test_nonzero_summary_is_rejected_even_without_status_child(report, counter):
    report[2].set(counter, "1")
    with pytest.raises(gate.GateError, match="nonzero"):
        check(report)


def fresh_aggregate_report(tmp_path):
    name = "remote-aggregate-" + uuid.uuid4().hex
    root = ET.Element("testsuites")
    suite = ET.SubElement(
        root, "testsuite", name=name, tests="2", skipped="0", errors="0", failures="0"
    )
    for module in gate.REMOTE_MODULES:
        ET.SubElement(suite, "testcase", classname=f"tests.{module}", name="aggregate_probe")
    path = tmp_path / "current-aggregate.xml"
    return path, root, name


def write_fresh_aggregate(path, root):
    started = time.time_ns()
    ET.ElementTree(root).write(path)
    # Automatic write mtimes can lag the wall clock on a coarser filesystem.
    # Stamp only this synthetic XML with a time actually observed after writing.
    observed_after_write = time.time_ns()
    os.utime(path, ns=(observed_after_write, observed_after_write))
    assert path.stat().st_mtime_ns >= started
    assert len(root.findall("testsuite/testcase")) == 2
    assert root[0].attrib["tests"] == "2"
    assert all(root[0].attrib[k] == "0" for k in ("skipped", "errors", "failures"))
    return started


def test_aggregate_fixture_repairs_coarse_write_mtime(tmp_path, monkeypatch):
    path, root, name = fresh_aggregate_report(tmp_path)
    before_calls = time.time_ns()
    coarse_mtime = before_calls - 5_000_000
    original_write = ET.ElementTree.write
    writes = []

    def coarse_write(tree, destination, *args, **kwargs):
        assert Path(destination) == path
        entered = time.time_ns()
        result = original_write(tree, destination, *args, **kwargs)
        # Model the observed Linux automatic-write timestamp independently of
        # this host filesystem's clock precision. Explicit utime stays real.
        os.utime(path, ns=(coarse_mtime, coarse_mtime))
        assert path.stat().st_mtime_ns < before_calls
        writes.append({"entered": entered, "finished": time.time_ns()})
        return result

    monkeypatch.setattr(ET.ElementTree, "write", coarse_write)
    for invalid in (False, True):
        if invalid:
            root.set("failures", "1")
        before = time.time_ns()
        started = write_fresh_aggregate(path, root)
        observed_mtime = path.stat().st_mtime_ns
        assert 0 < before <= started <= writes[-1]["entered"]
        assert writes[-1]["finished"] <= observed_mtime <= time.time_ns()
        assert observed_mtime >= started
        if invalid:
            assert ET.parse(path).getroot().attrib["failures"] == "1"
            with pytest.raises(gate.GateError, match="Root JUnit inconsistent counter: failures"):
                gate.validate_junit(path, name, started, 0)
        else:
            assert gate.validate_junit(path, name, started, 0)["total"] == 2
    assert len(writes) == 2


@pytest.mark.parametrize(
    "counter,value",
    [
        ("failures", "1"),
        ("errors", "1"),
        ("skipped", "1"),
        ("disabled", "1"),
        ("tests", "0"),
        ("tests", "3"),
        ("tests", "-1"),
        ("failures", "-1"),
        ("errors", "one"),
        ("skipped", "1.0"),
        ("disabled", ""),
        ("tests", "+2"),
        ("tests", " 2"),
    ],
)
def test_root_aggregate_cannot_contradict_fresh_valid_children(tmp_path, counter, value):
    path, root, name = fresh_aggregate_report(tmp_path)
    # Positive control proves this same fresh suite/modules/exit pass before
    # injecting only the aggregate contradiction. A different gate cannot mask it.
    started = write_fresh_aggregate(path, root)
    assert gate.validate_junit(path, name, started, 0)["total"] == 2
    root.set(counter, value)
    started = write_fresh_aggregate(path, root)
    assert ET.parse(path).getroot().attrib[counter] == value
    with pytest.raises(gate.GateError, match="Root JUnit"):
        gate.validate_junit(path, name, started, 0)


@pytest.mark.parametrize(
    "attributes",
    [
        {},
        {"tests": "2"},
        {"failures": "0"},
        {"tests": "2", "failures": "0", "errors": "0", "skipped": "0", "disabled": "0"},
        {"tests": "002", "skipped": "00"},
    ],
)
def test_optional_consistent_root_aggregate_accepts_fresh_report(tmp_path, attributes):
    path, root, name = fresh_aggregate_report(tmp_path)
    root.attrib.update(attributes)
    started = write_fresh_aggregate(path, root)
    assert gate.validate_junit(path, name, started, 0)["cases"] == dict.fromkeys(
        gate.REMOTE_MODULES, 1
    )


@pytest.mark.parametrize(
    "kind",
    [
        "empty",
        "only-r2",
        "only-r3",
        "foreign",
        "wrong-count",
        "wrong-run",
        "missing-count",
        "nested",
        "unnamed",
    ],
)
def test_unexecuted_stale_or_malformed_coverage_cannot_pass(report, kind):
    suite = report[2]
    if kind == "empty":
        suite.remove(suite[0])
        suite.remove(suite[0])
        suite.set("tests", "0")
    elif kind in {"only-r2", "only-r3"}:
        suite.remove(suite[1 if kind == "only-r2" else 0])
        suite.set("tests", "1")
    elif kind == "foreign":
        suite[1].set("classname", "tests.test_unrelated")
    elif kind == "wrong-count":
        suite.set("tests", "100")
    elif kind == "wrong-run":
        suite.set("name", "remote-previous-attempt")
    elif kind == "missing-count":
        del suite.attrib["tests"]
    elif kind == "nested":
        ET.SubElement(suite, "testsuite").append(ET.Element("testcase"))
    elif kind == "unnamed":
        del suite[1].attrib["name"]
    with pytest.raises(gate.GateError):
        check(report)


def test_successful_old_xml_does_not_override_pytest_failure(report):
    with pytest.raises(gate.GateError, match="pytest exit 2"):
        check(report, exit_code=2)


def test_old_file_timestamp_does_not_count_as_new_run(report):
    path = report[0]
    os.utime(path, ns=(1, 1))
    with pytest.raises(gate.GateError, match="Stale"):
        gate.validate_junit(path, "remote-fresh", 2, 0)


@pytest.mark.parametrize("kind", ["missing", "truncated", "symlink"])
def test_missing_truncated_or_linked_reports_fail(tmp_path, kind):
    path = tmp_path / "report.xml"
    if kind == "truncated":
        path.write_text("<testsuites><testsuite")
    elif kind == "symlink":
        target = tmp_path / "previous.xml"
        target.write_text("<testsuites/>")
        path.symlink_to(target)
    with pytest.raises(gate.GateError):
        gate.validate_junit(path, "remote-fresh", 0, 0)


def test_actual_preloaded_legacy_module_is_not_fixed_by_new_sys_path(tmp_path, monkeypatch):
    legacy, remote = tmp_path / "legacy", tmp_path / "remote"
    for root, value in ((legacy, "old"), (remote, "m4")):
        (root / "threaddesk").mkdir(parents=True)
        (root / "threaddesk" / "__init__.py").write_text(f"identity = {value!r}\n")
    # Preserve the genuine suite cache; load an actual alternate package into this one slot.
    spec = importlib.util.spec_from_file_location("threaddesk", legacy / "threaddesk/__init__.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setitem(sys.modules, "threaddesk", module)
    monkeypatch.syspath_prepend(str(remote))
    assert __import__("threaddesk").identity == "old"
    with pytest.raises(gate.GateError, match="Foreign cached TD module"):
        gate.imports(Path(__file__).resolve().parents[1] / "src", remote, "remote")
    assert sys.modules["threaddesk"] is module  # Gate did not delete or replace the cache.


def test_foreign_cached_kb_submodule_is_rejected(tmp_path, monkeypatch):
    module = ModuleType("kirabridge.ci_foreign_fixture")
    module.__file__ = str(tmp_path / "foreign.py")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    cached_td = sys.modules.get("threaddesk")
    td_src = Path(cached_td.__file__).resolve().parents[1] if cached_td else tmp_path / "td"
    with pytest.raises(gate.GateError, match="Foreign cached KB module"):
        gate.imports(Path(__file__).resolve().parents[1] / "src", td_src, "remote")
    assert sys.modules[module.__name__] is module


def test_resolved_import_outside_requested_source_fails(tmp_path, monkeypatch):
    module = ModuleType("ci_foreign_source")
    module.__file__ = str(tmp_path / "foreign.py")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    with pytest.raises(gate.GateError, match="Wrong import"):
        gate.bound_import(module.__name__, tmp_path / "expected")


@pytest.fixture
def pinned_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    (repo / "src").mkdir()
    (repo / "src" / "module.py").write_text("value = 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "src/module.py"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=CI gate fixture",
            "-c",
            "user.email=fixture@invalid",
            "commit",
            "-m",
            "fixture",
        ],
        check=True,
        capture_output=True,
    )
    pin = gate.git(repo, "rev-parse", "HEAD").decode().strip()
    return repo, pin


def test_actual_blob_content_and_inventory_pin(pinned_repo):
    repo, pin = pinned_repo
    result = gate.checkout(repo, pin, ["src"], src_count=1)
    assert set(result["files"]) == {"src/module.py"}
    assert result["commit"] == pin


def test_only_derived_cache_of_a_pinned_source_can_be_pruned(pinned_repo):
    repo, pin = pinned_repo
    source = repo / "src/module.py"
    cache = Path(py_compile.compile(str(source), doraise=True))
    assert cache.is_file()
    cleanup = []
    result = gate.checkout(repo, pin, ["src"], src_count=1, cache_log=cleanup)
    assert not cache.exists() and len(cleanup) == 1
    assert cleanup[0]["path"] == str(cache) and len(cleanup[0]["sha256"]) == 64
    assert source.read_text() == "value = 1\n" and len(result["files"]) == 1


def test_linked_source_directory_is_rejected_before_cache_cleanup(pinned_repo, tmp_path):
    repo, pin = pinned_repo
    foreign = tmp_path / "foreign-src"
    (repo / "src").rename(foreign)
    (repo / "src").symlink_to(foreign, target_is_directory=True)
    cache = Path(py_compile.compile(str(foreign / "module.py"), doraise=True))
    with pytest.raises(gate.GateError, match="Linked source directory"):
        gate.checkout(repo, pin, ["src"], cache_log=[])
    assert cache.exists()


@pytest.mark.parametrize("kind", ["orphan", "symlink", "linked-directory", "unknown-source"])
def test_cache_cleanup_never_removes_unowned_or_linked_data(pinned_repo, tmp_path, kind):
    repo, pin = pinned_repo
    cache = Path(py_compile.compile(str(repo / "src/module.py"), doraise=True))
    target = cache
    if kind == "orphan":
        target = cache.with_name("untracked.cpython-311.pyc")
        cache.rename(target)
    elif kind == "symlink":
        outside = tmp_path / "outside.pyc"
        outside.write_bytes(cache.read_bytes())
        cache.unlink()
        cache.symlink_to(outside)
    elif kind == "linked-directory":
        outside = tmp_path / "foreign-cache"
        cache.parent.rename(outside)
        cache.parent.symlink_to(outside, target_is_directory=True)
    elif kind == "unknown-source":
        (repo / "src/unknown.py").write_text("value = 'untracked'\n")
    with pytest.raises(gate.GateError):
        gate.checkout(repo, pin, ["src"], cache_log=[])
    assert target.exists()  # Validate the entire candidate list before removing any cache.


@pytest.mark.parametrize(
    "kind", ["wrong-pin", "modified", "untracked", "ignored", "missing", "symlink", "wrong-count"]
)
def test_checkout_rejects_foreign_or_mutated_source(pinned_repo, kind):
    repo, pin = pinned_repo
    path = repo / "src" / "module.py"
    count = 1
    if kind == "wrong-pin":
        pin = "0" * 40
    elif kind == "modified":
        path.write_text("value = 2\n")
    elif kind in {"untracked", "ignored"}:
        if kind == "ignored":
            (repo / ".gitignore").write_text("src/extra.py\n")
        (repo / "src" / "extra.py").write_text("shadow = True\n")
    elif kind == "missing":
        path.unlink()
    elif kind == "symlink":
        path.unlink()
        target = repo / "other.py"
        target.write_text("value = 1\n")
        path.symlink_to(target)
    elif kind == "wrong-count":
        count = 276
    with pytest.raises(gate.GateError):
        gate.checkout(repo, pin, ["src"], src_count=count)


def test_workflow_checkout_pins_match_the_gate_constants():
    """Checkout refs must resolve to the pins enforced by the local gate."""
    import re

    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text()
    pinned = re.findall(r"repository:\s*landjunge/(\S+)\s*\n\s*ref:\s*([^\n]+)", workflow)
    thread_desk = [ref for repo, ref in pinned if repo == "ThreadDesk"]
    assert {repo.lower(): ref for repo, ref in pinned if repo != "ThreadDesk"} == {
        "tollgate": "${{ steps.legacy-td.outputs.tollgate }}"
    }
    assert thread_desk == ["${{ steps.legacy-td.outputs.sha }}", gate.REMOTE_TD]
    read_pin = workflow.split("id: legacy-td\n", 1)[1].split("\n      - name:", 1)[0]
    assert "from scripts.ci_remote_tests import LEGACY_TD; print(LEGACY_TD)" in read_pin
    assert '[[ "$pin" =~ ^[0-9a-f]{40}$ ]]' in read_pin
    assert "printf 'sha=%s" in read_pin
    assert '"$pin" >> "$GITHUB_OUTPUT"' in read_pin
    assert re.fullmatch(r"[0-9a-f]{40}", gate.LEGACY_TD)
    assert "from scripts.ci_remote_tests import TOLLGATE; print(TOLLGATE)" in read_pin
    assert '[[ "$tollgate_pin" =~ ^[0-9a-f]{40}$ ]]' in read_pin
    assert "printf 'tollgate=%s" in read_pin
    assert '"$tollgate_pin" >> "$GITHUB_OUTPUT"' in read_pin
    assert re.fullmatch(r"[0-9a-f]{40}", gate.TOLLGATE)


def test_manual_scopes_run_windows_for_linux_windows_and_all_and_macos_only_for_all():
    """The automatic KirOS pin gets Linux and Windows, never hosted macOS."""
    root = Path(__file__).resolve().parents[1] / ".github/workflows"
    ci = (root / "ci.yml").read_text()
    pin = (root / "kiros-pin.yml").read_text()
    assert "options: [linux, linux-windows, all]" in ci
    windows = ci.split("  windows-startup:\n", 1)[1].split("    runs-on:", 1)[0]
    assert "name: Windows import and CLI startup (3.11)" in windows
    assert (
        "if: github.event_name != 'workflow_dispatch' || inputs.scope == 'all'"
        " || inputs.scope == 'linux-windows'" in windows
    )
    assert "'linux'" not in windows  # plain linux scope still skips Windows
    # Only Apple Silicon runs on GitHub, and only in the manual 'all' scope.
    matrix = ci.split("include: >-", 1)[1].split("runs-on:", 1)[0]
    gate, choices = matrix.split(
        "github.event_name == 'workflow_dispatch' && inputs.scope == 'all' &&"
    )
    assert "macos-" not in gate
    assert choices.strip().endswith(") }}")
    values = choices.strip().removesuffix(") }}")
    full, regular = (json.loads(row.strip().strip("'")) for row in values.split("||"))
    assert regular == [
        {"os": "ubuntu-24.04", "runner": "ubuntu-24.04", "python": version}
        for version in ("3.11", "3.13")
    ]
    assert full == [*regular, {"os": "macos-15", "runner": "macos-15", "python": "3.11"}]
    assert "macos-build-main.yml" not in pin and "macos-arm-pkg.yml" not in pin
    assert "linux-windows" not in matrix
    assert "-f scope=linux-windows" in pin
    assert "scope=all" not in pin
    # A skipped Windows job leaves the run green, so the pin checks its conclusion itself.
    assert 'startswith("Windows import and CLI startup")' in pin
    # KirOS CI dispatches the pin from a running job: the pin waits for unfinished checks.
    assert "grep -qv '^completed:' || break" in pin
