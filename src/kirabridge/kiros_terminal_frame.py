"""Interpret a KirOS-owned terminal frame using the existing CLI adapters."""

import json
import sys
from types import SimpleNamespace

from kirabridge.cli_adapters import adapter_for


def inspect_worker_input(cli, frame):
    """Reuse the terminal adapter for an empty composer and the exact inserted draft."""
    adapter = adapter_for(cli)
    binding = SimpleNamespace(
        ready_pattern={
            "codex": r"›(?: Ask Codex to do anything)?",
            "claude": "❯",
            "grok": r"│\s*❯\s*│",
        }.get(cli, "(?!)"),
        busy_pattern=r"\[stop\]|esc to interrupt|Thinking…",
        codex_thread_id=None,
        codex_rollout_path=None,
    )
    before = frame["before"]
    if frame.get("observe_model_menu") == "true" or "confirm_model_label" in frame:
        if cli == "opencode":
            menu = adapter.observe(before, binding).get("model_menu")
            if not menu:
                if frame.get("observe_model_menu") == "true":
                    current = adapter.current_zen_model(before, binding)
                    if current:
                        return {"confirmed": False, "current_model_footer": {"label": current}}
                return {"confirmed": False}
            labels = menu["labels"]
            highlight = frame.get("opencode_model_highlight")
            if "confirm_model_label" in frame:
                offset = {"enter": 0, "up": -1, "down": 1}.get(frame.get("model_key"))
                if highlight not in labels or offset is None:
                    return {"confirmed": False}
                index = labels.index(highlight) + offset
                return {
                    "confirmed": (
                        0 <= index < len(labels) and labels[index] == frame["confirm_model_label"]
                    )
                }
            if highlight in labels:
                menu["highlighted"] = highlight
            return {"confirmed": True, "menu": menu}
        if cli == "claude":
            from kirabridge.cli_adapters.claude import current_model_after_selection, model_picker

            menu = model_picker(before)
            if menu is None:
                if frame.get("observe_model_menu") == "true" and "confirm_model_label" not in frame:
                    label = current_model_after_selection(before, binding)
                    if label is not None:
                        return {"confirmed": False, "current_model_footer": {"label": label}}
                return {"confirmed": False}
            if "confirm_model_label" not in frame:
                return {"confirmed": True, "menu": menu}
            offset = {"up": -1, "down": 1, "session": 0}.get(frame.get("model_key"))
            if offset is None:
                return {"confirmed": False}
            index = menu["highlighted"] - 1 + offset
            labels = menu["labels"]
            return {
                "confirmed": (
                    0 <= index < len(labels)
                    and labels[index] is not None
                    and labels[index] == frame["confirm_model_label"]
                )
            }
        if cli != "codex":
            return {"confirmed": False}
        observation = adapter.observe(before, binding)
        menu = observation.get("model_menu")
        if not menu:
            reasoning = observation.get("reasoning_menu")
            if reasoning and frame.get("observe_model_menu") == "true":
                return {"confirmed": False, "reasoning_menu": reasoning}
            if frame.get("observe_model_menu") == "true":
                model = adapter.current_model_footer(before, binding)
                if model:
                    return {"confirmed": False, "current_model_footer": model}
            return {
                "confirmed": bool(
                    reasoning
                    and frame.get("model_key") == "session"
                    and frame.get("confirm_model_label") == reasoning["model_label"]
                    and reasoning["session_effort"] is not None
                    and frame.get("confirm_model_effort") == reasoning["session_effort"]
                )
            }
        if "confirm_model_label" in frame:
            offset = {"enter": 0, "up": -1, "down": 1}.get(frame.get("model_key", "enter"))
            if offset is None:
                return {"confirmed": False}
            index = menu["highlighted"] - menu.get("first_row", 1) + offset
            return {
                "confirmed": (
                    0 <= index < len(menu["labels"])
                    and menu["labels"][index] == frame["confirm_model_label"]
                )
            }
        return {"confirmed": True, "menu": menu}
    if frame.get("return") == "true":
        state = adapter.return_readiness(before, binding)
        return {"confirmed": state["ready"] and "return" in state.get("allowed_actions", ())}
    prompt = frame["prompt"]
    if not adapter.allows_text(prompt, True):
        return {"confirmed": False}
    observed = adapter.observe(before, binding)
    ready = bool(
        observed["ready"]
        and observed["input_empty"]
        and "submit" in observed.get("allowed_actions", ())
    )
    return {
        "confirmed": ready
        and (
            "after" not in frame
            or adapter.insertion_observed(
                frame["after"], prompt, before, columns=int(frame.get("columns", 0))
            )
        )
    }


def main():
    frame = json.loads(sys.stdin.buffer.read(131073))
    print(json.dumps(inspect_worker_input(sys.argv[1], frame)))


if __name__ == "__main__":
    main()
