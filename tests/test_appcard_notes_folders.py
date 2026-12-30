import pytest

from kirabridge.appcards import schema


@pytest.mark.parametrize(
    "operation,effect,names",
    [
        ("create_folder", "write", ["name"]),
        ("rename_folder", "destructive", ["folder", "name"]),
        ("delete_empty_folder", "destructive", ["folder", "name"]),
        ("list_folder", "read", ["folder"]),
        ("attachments", "read", ["note"]),
        ("accounts", "read", []),
    ],
)
def test_notes_effect_and_parameters(operation, effect, names):
    params = {name: "{" + name + "}" for name in names}
    route = {"adapter": "macos.notes", "operation": operation, "params": params}
    action = {"effect": effect, "params": dict(params)}
    schema.validate_adapter_route(action, route, "notes")
    with pytest.raises(ValueError):
        schema.validate_adapter_route(
            {**action, "effect": "write" if effect == "read" else "read"}, route, "notes"
        )
    with pytest.raises(ValueError):
        schema.validate_adapter_route(action, {**route, "params": {"injected": "value"}}, "notes")


@pytest.mark.parametrize(
    "issue",
    [
        None,
        "changed",
        "truncated",
        "another_account",
        "same_folder",
        "source_still_present",
        "wrong_id",
        "read_error",
        "ambiguous",
        "partial_title",
        "wrong_object_id",
        "typography",
    ],
)
def test_verify_one_move_by_id_and_preserved_content(issue):
    import json
    from types import SimpleNamespace

    from kirabridge.appcards import execute

    def route(name):
        return dict(adapter="macos.notes", operation=name)

    def reference(folder):
        return "kbref:" + json.dumps(
            [{"class": "folder", "id": folder}, {"class": "note", "id": "N"}]
        )

    calls = []
    requested = {
        "partial_title": "Tri",
        "wrong_object_id": "x-coredata://n",
        "typography": "  TRIP -   'Cafe\u0301'...  ",
    }.get(issue, "Trip")
    title = {"wrong_object_id": "x-coredata://N", "typography": "Trip — ‘Café’…"}.get(issue, "Trip")

    def run(selected, values):
        op = selected["operation"]
        calls.append(op)
        moved = "move" in calls
        if op == "read":
            assert values["note"] == ("N" if moved else requested)
            if moved and issue == "read_error":
                raise OSError("private")
            value = dict(
                note="N",
                ref=reference("B" if moved or issue == "same_folder" else "A"),
                title=title,
                text="PRIVATE" + ("!" if moved and issue == "changed" else ""),
                attachments=0,
                truncated=bool(moved and issue == "truncated"),
            )
        elif op == "folders":
            value = [
                dict(folder="A", name="Inbox", account="Work"),
                dict(folder="B", name="Archive", account="Work"),
            ]
            if issue == "ambiguous":
                value.append(dict(folder="C", name="Archive", account="Work"))
        elif op == "accounts":
            value = [
                dict(name="Work", account="new" if moved and issue == "another_account" else "id")
            ]
        else:
            assert op == "move"
            return dict(
                accepted=True,
                value=dict(note="other" if issue == "wrong_id" else "N", ref=reference("B")),
                verification="not_confirmed" if issue == "source_still_present" else "readback",
            )
        return {"accepted": True, "value": value}

    actions = [dict(effect="read", routes=[route(x)]) for x in ("accounts", "folders", "read")]
    plan = dict(
        script=SimpleNamespace(run=run),
        card={"actions": actions},
        app_name="Notes",
        route=route("move"),
        values={"note": requested, "folder": "Archive"},
    )
    reply = execute.run_scripted(plan)
    assert reply["success"] and calls.count("move") == 1
    assert "PRIVATE" not in repr(reply)
    assert reply["verification"] == (
        "readback" if issue in (None, "typography") else "not_confirmed"
    )
