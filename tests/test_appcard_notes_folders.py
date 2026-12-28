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
