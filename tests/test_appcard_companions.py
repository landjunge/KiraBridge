from types import SimpleNamespace

import pytest
from test_appcards import tool_card

from kirabridge.appcards import runtime, schema, search


def preview():
    card = tool_card()
    card.update(id="macos.com.apple.preview", app={"id": "com.apple.Preview", "name": "Preview"})
    card["actions"][0]["routes"][0].update(
        tool="atlas-pdf", args=["page-count", "{source}"], stdout="{target}"
    )
    return card


def test_companion_evidence_follows_app_version_without_apple_events(monkeypatch):
    subject = preview()
    schema.validate(subject)
    assert not runtime.tool_card(subject)
    assert runtime.tool_card(tool_card())
    app = {"bundle": "/mock/Preview.app", "build": "2", "version": "1"}
    monkeypatch.setattr(runtime, "installed", lambda bundle: app)
    monkeypatch.setattr(runtime, "language", lambda: "de")
    monkeypatch.setattr(runtime, "execution_fingerprint", lambda path: pytest.fail("Apple Events"))
    monkeypatch.setattr(runtime, "runner_fingerprint", lambda tool: "runner")
    assert runtime.ranked({"card": subject, "receipts": []})[0] == app


def test_companions_require_reviewed_commands_and_file_parameters():
    subject = preview()
    action = subject["actions"][0]
    route = action["routes"][0]
    route.update(tool="simctl", args=["list", "-j", "runtimes"])
    schema.validate(subject)
    route["args"] = ["list", "-j", "devices"]
    schema.validate(subject)
    for args in (["erase", "all"], ["boot", "booted"], ["list", "-j", "devices", "available"]):
        route["args"] = args
        with pytest.raises(schema.CardError, match="unreviewed"):
            schema.validate(subject)
    route.update(tool="cupsfilter", args=["{source}"])
    action["params"]["source"] = {"type": "text"}
    with pytest.raises(schema.CardError, match="expected file input"):
        schema.validate(subject)


def test_missing_or_non_executable_companion_is_not_available(tmp_path, monkeypatch):
    helper = tmp_path / "pdf.js"
    tools = {}
    monkeypatch.setattr(
        runtime, "atlas_modules", lambda: (SimpleNamespace(TOOLS={"macos": tools}), None)
    )
    action = preview()["actions"][0]
    assert search.available({}, action) == (False, "app_helper_missing")
    helper.touch()
    tools["atlas-pdf"] = str(helper)
    monkeypatch.setattr(runtime.os, "access", lambda *args: False)
    assert search.available({}, action) == (False, "app_helper_missing")
    monkeypatch.setattr(runtime.os, "access", lambda *args: True)
    assert search.available({}, action) == (True, None)


def test_a2m_only_offline_events_from_file_to_fresh_target():
    card = preview()
    action = card["actions"][0]
    for key in ("gate", "gain", "velocity"):
        action["params"][key] = {"type": "integer"}
    route = action["routes"][0]
    valid = ["events", "{source}", "gate={gate}", "input={gain}", "velocity={velocity}"]
    route.update(tool="atlas-a2m", args=valid)
    schema.validate(card)
    assert not runtime.tool_card(card)
    for args in (["record"], valid + ["play"], valid[:-1]):
        route["args"] = args
        with pytest.raises(schema.CardError, match="unreviewed"):
            schema.validate(card)
    route["args"] = valid
    action["params"]["source"] = {"type": "text"}
    with pytest.raises(schema.CardError, match="expected file input"):
        schema.validate(card)


def test_live_set_offline_summary_and_tempo_copy():
    subject = preview()
    action = subject["actions"][0]
    route = action["routes"][0]
    route.update(tool="atlas-liveset", args=["summary", "{source}"])
    schema.validate(subject)
    action["params"]["bpm"] = {"type": "integer", "min": 20, "max": 999}
    route["args"] = ["tempo", "{source}", "{bpm}"]
    schema.validate(subject)
    for args in (["launch", "{source}"], ["tempo", "{source}", "100"], ["play"]):
        route["args"] = args
        with pytest.raises(schema.CardError, match="unreviewed"):
            schema.validate(subject)


def test_authority_observations_require_explicit_input_and_fresh_report():
    subject = preview()
    action = subject["actions"][0]
    route = action["routes"][0]
    action["params"]["source"]["kind"] = "directory"
    for name in ("source_id", "producer", "format"):
        action["params"][name] = {"type": "text"}
    route.update(tool="atlas-authority", args=["report", "{source}", "{source_id}", "{format}"])
    schema.validate(subject)
    route["args"] = ["workflow", "{source}", "{source_id}", "{producer}", "{format}"]
    schema.validate(subject)
    for args in (["report"], ["report", "{source}", "--store", "{format}"]):
        route["args"] = args
        with pytest.raises(schema.CardError, match="unreviewed"):
            schema.validate(subject)


def test_vrc_get_only_permits_explicit_project_info():
    subject = preview()
    action = subject["actions"][0]
    action["params"]["source"]["kind"] = "directory"
    route = action["routes"][0]
    route.update(
        tool="vrc-get", args=["info", "project", "--project", "{source}", "--json-format", "1"]
    )
    schema.validate(subject)
    for args in (["info", "project"], ["resolve", "--project", "{source}"], ["update"]):
        route["args"] = args
        with pytest.raises(schema.CardError, match="unreviewed"):
            schema.validate(subject)


@pytest.mark.parametrize("tool,mode", [("studio-jar", "tf"), ("studio-javap", "-public")])
def test_android_studio_only_lists_or_reports(tool, mode):
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool=tool, args=[mode, "{source}"])
    schema.validate(subject)
    for args in (["xf", "{source}"], ["-c", "{source}"], ["-classpath", "{source}"]):
        route["args"] = args
        with pytest.raises(schema.CardError, match="unreviewed"):
            schema.validate(subject)


@pytest.mark.parametrize("markers", [("TODO", "FIXME"), ("<<<<<<<", ">>>>>>>")])
@pytest.mark.parametrize("tool", ["ide-search", "cursor-search", "vscode-search"])
def test_ide_search_fixed_patterns(markers, tool):
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    a, b = markers
    route.update(tool=tool, args=["--no-config", "-n", "-F", "-e", a, "-e", b, "{source}"])
    schema.validate(subject)
    route["args"][0] = "--pre"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_anytrans_local_wav_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.pop("stdout", None)
    args = (
        "-nostdin -n -v error -protocol_whitelist file -f wav -i {source} -map "
        "0:a:0 -map_metadata -1 -ac 1 -ar 16000 -c:a pcm_s16le -f wav {target}"
    )
    route.update(tool="anytrans-wav", args=args.split())
    schema.validate(subject)
    for old, new in (("file", "http"), ("-n ", "-y "), ("wav", "concat")):
        route["args"] = args.replace(old, new).split()
        with pytest.raises(schema.CardError, match="unreviewed"):
            schema.validate(subject)


@pytest.mark.parametrize("mode", ["version", "nyquist"])
def test_audacity_diagnostics_only(mode):
    subject = preview()
    action = subject["actions"][0]
    action["params"].pop("source")
    route = action["routes"][0]
    route.update(tool="audacity-check", args=[mode])
    schema.validate(subject)
    route["args"] = ["register"]
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_fusion_summary_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="fusion-report", args=["summary", "{source}"])
    schema.validate(subject)
    route["args"][0] = "extract"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


@pytest.mark.parametrize("mode", ["prefix", "contains", "exclude"])
def test_automator_text_only(mode):
    subject = preview()
    action = subject["actions"][0]
    action["params"]["term"] = {"type": "text"}
    route = action["routes"][0]
    route.update(tool="automator-filter", args=[mode, "{source}", "{term}"])
    schema.validate(subject)
    route["args"][0] = "workflow"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_beatunes_header_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="beatunes-report", args=["header", "{source}"])
    schema.validate(subject)
    route["args"][0] = "update"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


@pytest.mark.parametrize("spec", ["box width depth height", "cylinder radius height"])
def test_blender_solids_only(spec):
    subject = preview()
    action = subject["actions"][0]
    action["params"].pop("source")
    mode, *dims = spec.split()
    for name in dims:
        action["params"][name] = {"type": "integer", "min": 1, "max": 1000}
    route = action["routes"][0]
    route.update(tool="blender-solid", args=[mode] + ["{" + k + "}" for k in dims])
    schema.validate(subject)
    route["args"][0] = "script"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_books_local_export_only():
    subject = preview()
    action = subject["actions"][0]
    action["params"]["book_title"] = {"type": "text"}
    route = action["routes"][0]
    route.update(tool="books-epub", args=["create", "{source}", "{book_title}"])
    schema.validate(subject)
    route["args"][0] = "import"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_boop_only_approved_text_operations():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="boop-text", args=["FormatJSON", "{source}"])
    schema.validate(subject)
    route["args"][0] = "EvalJavascript"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


@pytest.mark.parametrize("mode", ["check", "convert"])
def test_boss_files_only(mode):
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="boss-wave", args=[mode, "{source}"])
    schema.validate(subject)
    route["args"][0] = "transfer"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


@pytest.mark.parametrize("mode", ["portrait", "landscape", "square"])
def test_capcut_stills_only(mode):
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="capcut-crop", args=[mode, "{source}"])
    schema.validate(subject)
    route["args"][0] = "upload"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_ccc_sizes_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="ccc-details", args=["sizes", "{source}"])
    schema.validate(subject)
    route["args"][0] = "start"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_chess_position_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="chess-board", args=["position", "{source}"])
    schema.validate(subject)
    route["args"][0] = "command"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_codecows_literal_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="codecows-find", args=["find", "{source}"])
    schema.validate(subject)
    route["args"][0] = "insert"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_codex_parameter_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="codex-parameter", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_cr8_parameter_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="cr8-parameter", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_cr8_exact_bundle_exception():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.CR8 Sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    schema.validate(subject)
    subject["app"]["id"] += " "
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_crossover_list_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="crossover-cab", args=["list", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_cuemix_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="cuemix-layout", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_resolve_check_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="resolve-lut", args=["check", "{source}"])
    schema.validate(subject)
    route["args"][0] = "render"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_disk_image_report_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="disk-image-info", args=["report", "{source}"])
    schema.validate(subject)
    route["args"][0] = "attach"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_djay_search_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="djay-mapping", args=["search", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_electric200_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="waves-scale", args=["electric200", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_electric88_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="waves-scale", args=["electric88", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_flow_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="waves-scale", args=["flow", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_grand80_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="waves-scale", args=["grand80", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_grand80_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.Electric Grand 80"
    subject["id"] = "macos.com.wavesaudio.electric-grand-80"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_element_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="element-scale", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_eos_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="eos-default", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_ezmix_check_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="ezmix-check", args=["check", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_flstudio_header_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="flp-header", args=["header", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_flstudio_missing_short_version_is_scoped(tmp_path):
    import plistlib

    file = tmp_path / "Contents" / "Info.plist"
    file.parent.mkdir()
    for app_id in ["com.image-line.flstudio", "example.other"]:
        info = {"CFBundleIdentifier": app_id, "CFBundleVersion": "20.8.4.2072"}
        file.write_bytes(plistlib.dumps(info))
        actual = runtime._read_bundle(str(tmp_path), app_id)
        if app_id == "example.other":
            assert actual is None
        else:
            assert actual["version"] == actual["build"] == "20.8.4.2072"
        info["CFBundleShortVersionString"] = "20"
        file.write_bytes(plistlib.dumps(info))
        assert runtime._read_bundle(str(tmp_path), app_id)["version"] == "20"


def test_rhapsody_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.Grand Rhapsody"
    subject["id"] = "macos.com.wavesaudio.grand-rhapsody"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_gtr_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.GTR 3.5"
    subject["id"] = "macos.com.wavesaudio.gtr-3.5"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_gtrsolo_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.GTRSolo 3.5"
    subject["id"] = "macos.com.wavesaudio.gtrsolo-3.5"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_prsarchon_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.PRS Archon"
    subject["id"] = "macos.com.wavesaudio.prs-archon"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_prsdallas_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.PRS Dallas"
    subject["id"] = "macos.com.wavesaudio.prs-dallas"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_prsv9_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.PRS V9"
    subject["id"] = "macos.com.wavesaudio.prs-v9"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_studioverse_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.StudioVerse Instruments"
    subject["id"] = "macos.com.wavesaudio.studioverse-instruments"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_flow_bundle_id_requires_exact_card():
    subject = preview()
    subject["app"]["id"] = "com.WavesAudio.Flow Motion"
    subject["id"] = "macos.com.wavesaudio.flow-motion"
    schema.validate(subject)
    subject["id"] = "macos.com.wavesaudio.cr8-sampler"
    with pytest.raises(schema.CardError, match="invalid identifier"):
        schema.validate(subject)


def test_garageband_info_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="band-info", args=["info", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_desktop_stats_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="desktop-patch", args=["stats", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_rhapsody_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="rhapsody-scale", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_grapher_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="grapher-form", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_gtr_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="gtr-scale", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_gtrsolo_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="gtrsolo-scale", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_heatup_check_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="heatup-check", args=["check", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_guide_duration_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="guide-time", args=["duration", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_hybrid_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="hybrid-info", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_hype_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="hype-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_icontrols_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="icontrols-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_idle_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="idle-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_imazing_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="imazing-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_imovie_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="imovie-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_intromate_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="intromate-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_iterm_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="iterm-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_rx12_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="rx12-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_keka_unpack_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="keka-xz", args=["unpack", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_kiesel_export_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="kiesel-graph", args=["export", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_lyricsx_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="lyricsx-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_mamp_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="mamp-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_motiondesigner_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="motiondesigner-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_moviemator_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="moviemator-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_mpcbeats_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="mpcbeats-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_mpcexpansion_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="mpcexpansion-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_mylio_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="mylio-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_notability_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="notability-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_orbstack_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="orbstack-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_ovox_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="ovox-scale", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_prsarchon_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="prssupermodels-scale", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_qlmarkdown_render_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="qlmarkdown-render", args=["render", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_shapr3d_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="shapr3d-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_studioverse_lookup_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="studioverse-scale", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "play"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_spkg_inspect_only():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="spkg-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "send"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


@pytest.mark.parametrize("direction", ["spaces", "tabs"])
@pytest.mark.parametrize("width", [2, 4, 8])
def test_tabify_fixed_width_only(direction, width):
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="tabify-index", args=[f"{direction}-{width}", "{source}"])
    schema.validate(subject)
    route["args"][0] = f"{direction}-0"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_time_machine_only_checks_exclusion():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="timemachine-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "addexclusion"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_unity_hub_only_checks_editor():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="unityhub-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "install"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_velvet_only_looks_up_parameters():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="velvet-info", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "install"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_videoeraser_only_looks_up_entries():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="videoeraser-info", args=["lookup", "{source}"])
    schema.validate(subject)
    route["args"][0] = "install"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_vlc_only_inspects_duration():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="vlc-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "install"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)


def test_vmware_only_inspects_capacity():
    subject = preview()
    route = subject["actions"][0]["routes"][0]
    route.update(tool="vmware-index", args=["inspect", "{source}"])
    schema.validate(subject)
    route["args"][0] = "install"
    with pytest.raises(schema.CardError, match="unreviewed"):
        schema.validate(subject)
