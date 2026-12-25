from test_appcard_run import finder_card

from kirabridge.appcards import icons, library, package, runtime


def install(tmp_path, monkeypatch, platform="macos"):
    store = tmp_path / "store"
    library.add(store, package.build(finder_card()))
    monkeypatch.setattr(runtime, "host_platform", lambda: platform)
    monkeypatch.setattr(icons, "_known", {})
    return store


def test_icon_of_the_installed_app_is_rendered_once(tmp_path, monkeypatch):
    store, calls = install(tmp_path, monkeypatch), []

    def render(ids):
        calls.append(ids)
        return {i: "cGljdHVyZQ==" for i in ids}

    monkeypatch.setattr(icons, "render", render)
    expected = {finder_card()["id"]: {"kind": "app", "png": "cGljdHVyZQ=="}}
    assert icons.icons(store) == expected
    assert icons.icons(store) == expected
    assert calls == [["com.apple.finder"], []]


def test_an_app_without_an_icon_is_marked_missing(tmp_path, monkeypatch):
    store = install(tmp_path, monkeypatch)
    monkeypatch.setattr(icons, "render", lambda ids: {})
    assert icons.icons(store) == {finder_card()["id"]: {"kind": "missing"}}


def test_a_failing_renderer_does_not_break_the_list(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("no osascript")

    monkeypatch.setattr(icons.sys, "platform", "darwin")
    monkeypatch.setattr(icons.subprocess, "run", fail)
    assert icons.render(["com.apple.finder"]) == {}
