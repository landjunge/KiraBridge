"""The shared catalog preserves existing grants and exact session boundaries."""

import pytest
from pydantic import ValidationError

from kirabridge.bridge_core.config import Config
from kirabridge.kiros_api import team_role_profiles
from kirabridge.roles import TEAM_ROLE_IDS, TEAM_WRITERS, RoleProfilesConfig


def test_builtin_profiles_keep_existing_team_roles_and_global_housekeeper():
    roles = {role["id"]: role for role in team_role_profiles(product="kiros")}
    assert {key for key, role in roles.items() if role["scope"] == "team"} == set(TEAM_ROLE_IDS)
    assert {key for key, role in roles.items() if role["team_selectable"]} == {
        "coordinator",
        "worker",
    }
    assert TEAM_WRITERS == {"coordinator", "worker", "reviewer"}
    assert roles["housekeeper"]["scope"] == "global"
    assert not roles["housekeeper"]["permissions"] and not roles["housekeeper"]["tools"]
    assert all("model" not in role and "cli" not in role for role in roles.values())
    assert "roles" not in Config().model_dump()


def test_product_specification_extends_only_the_selected_app():
    config = Config.model_validate(
        {
            "roles": {
                "products": {
                    "threaddesk": {
                        "worker": {
                            "tasks": ["check_index"],
                            "permissions": ["team.read", "workspace.read"],
                            "tools": ["td_search_threads"],
                            "communication": ["cite_original"],
                        }
                    }
                }
            }
        }
    )
    base = next(role for role in team_role_profiles(config) if role["id"] == "worker")
    other = next(
        role for role in team_role_profiles(config, product="kiros") if role["id"] == "worker"
    )
    extended = next(
        role for role in team_role_profiles(config, product="threaddesk") if role["id"] == "worker"
    )
    assert base == other
    assert extended == {
        **base,
        "product": "threaddesk",
        "tasks": [*base["tasks"], "check_index"],
        "permissions": [*base["permissions"], "workspace.read"],
        "tools": [*base["tools"], "td_search_threads"],
        "communication": [*base["communication"], "cite_original"],
    }
    assert "workspace.read" not in config.principals["local"].capabilities
    extended["tools"].clear()
    assert next(role for role in team_role_profiles() if role["id"] == "worker")["tools"]


@pytest.mark.parametrize("override", [{"team_selectable": True}, {"scope": "team"}])
def test_product_specification_cannot_override_role_boundaries(override):
    with pytest.raises(ValidationError):
        RoleProfilesConfig.model_validate({"products": {"kiros": {"housekeeper": override}}})
