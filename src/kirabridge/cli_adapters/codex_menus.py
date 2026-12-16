"""Recognize supported Codex menus; never grant approvals or send a key.

Only the captured resume selector is a supported confirmation menu. Unknown
menus and permission dialogs do not become generic Enter/approval actions.
"""

import re

from ._legacy_readiness import input_view


def _picker_rows(visible, pattern):
    """Recognize rows and renderer wraps aligned to the description column."""
    rows = []
    description_column = None
    for line in visible:
        match = pattern.fullmatch(line)
        if match:
            rows.append(match)
            description_column = match.start("description")
        elif (
            description_column is None
            or not re.fullmatch(r" " * description_column + r"[^\s›↑↓].*", line)
            or re.search(r"Approval required|esc to interrupt|tab to queue message", line)
        ):
            return []
    return rows


def model_selector(text):
    """Read the exact visible model picker, excluding descriptions and scrollback."""
    titles = list(re.finditer(r"(?m)^[ \t]*Select Model and Effort[ \t]*$", text))
    if not titles:
        return None
    lines = [line.rstrip() for line in text[titles[-1].start() :].splitlines() if line.strip()]
    if not 4 <= len(lines) <= 66 or lines[-1].strip() != "enter select · esc back":
        return None
    visible = lines[1:-1]
    clipped_above = visible[0].strip() == "↑"
    clipped_below = visible[-1].strip() == "↓"
    visible = visible[int(clipped_above) : len(visible) - int(clipped_below)]
    rows = _picker_rows(
        visible,
        re.compile(
            r" *(› )?([1-9][0-9]*)\. (GPT-[A-Za-z0-9. -]{1,120}?)( \(current\))?"
            r" {2,}(?P<description>\S[^\n]*)"
        ),
    )
    if len(rows) < 2 or not all(rows):
        return None
    first = int(rows[0][2])
    if (
        (first != 1) != clipped_above
        or [int(row[2]) for row in rows] != list(range(first, first + len(rows)))
        or sum(bool(row[1]) for row in rows) != 1
        or len({row[3].rstrip() for row in rows}) != len(rows)
    ):
        return None
    current = [int(row[2]) for row in rows if row[4]]
    if len(current) > 1 or (not current and not (clipped_above or clipped_below)):
        return None
    return {
        "labels": [row[3].rstrip() for row in rows],
        "highlighted": next(int(row[2]) for row in rows if row[1]),
        "current": current[0] if current else None,
        **({"first_row": first} if first != 1 else {}),
    }


def reasoning_selector(text):
    """Recognize the current model-specific reasoning dialog without permitting input."""
    titles = list(
        re.finditer(
            r"(?m)^[ \t]*Select Reasoning Level for (GPT-[A-Za-z0-9. -]{1,120})[ \t]*$",
            text,
        )
    )
    if not titles:
        return None
    title = titles[-1]
    lines = [line.rstrip() for line in text[title.end() :].splitlines() if line.strip()]
    footer = lines[-1].strip() if lines else ""
    if not 3 <= len(lines) <= 20 or footer not in {
        "enter select · esc back",
        "enter default · s session · esc back",
    }:
        return None
    rows = _picker_rows(
        lines[:-1],
        re.compile(
            r" *(› )?([1-9][0-9]*)\. "
            r"(Low|Medium|High|Extra [Hh]igh|Max|Ultra|More reasoning…)"
            r"(?: \((?:current|default)\))? {2,}(?P<description>\S[^\n]*)"
        ),
    )
    if (
        len(rows) < 2
        or [int(row[2]) for row in rows] != list(range(1, len(rows) + 1))
        or sum(bool(row[1]) for row in rows) != 1
        or len({row[3] for row in rows}) != len(rows)
    ):
        return None
    effort = next(row[3].lower() for row in rows if row[1])
    safe_efforts = {"low": "low", "medium": "medium", "high": "high", "extra high": "xhigh"}
    return {
        "model_label": title[1].rstrip(),
        "session_effort": safe_efforts.get(effort)
        if footer == "enter default · s session · esc back"
        else None,
    }


def resume_selector(text):
    titles = list(re.finditer(r"(?m)^[ \t]*Resume a previous session[ \t]*$", text))
    if not titles:
        return False
    lines = [line.strip(" \t") for line in text[titles[-1].start() :].splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) < 6:
        return False
    position = re.fullmatch(
        r"─{3,}[ \t]*([0-9]+)[ \t]*/[ \t]*([0-9]+)[ \t]*·[ \t]*[0-9]+%[ \t]*─+",
        lines[-3],
    )
    if position is None:
        return False
    wide = bool(
        re.fullmatch(
            r"enter resume[ \t]+esc exit[ \t]+⌃c exit[ \t]+tab focus sort/filter"
            r"[ \t]+←/→ change option",
            lines[-2],
        )
        and re.fullmatch(
            r"⌃o comfortable view[ \t]+⌃t transcript[ \t]+⌃e expand[ \t]+↑/↓ browse",
            lines[-1],
        )
    )
    compact_nonempty = bool(
        1 <= int(position[1]) <= int(position[2])
        and any(re.match(r"›[ \t]+\S", line) for line in lines[1:-3])
        and re.fullmatch(
            r"enter resume[ \t]+⌃a archive[ \t]+esc exit[ \t]+⌃c exit"
            r"[ \t]+tab focus[ \t]+←/→ option",
            lines[-2],
        )
        and re.fullmatch(r"⌃o comfy[ \t]+⌃t preview[ \t]+⌃e exp[ \t]+↑/↓ browse", lines[-1])
    )
    wide_archive_nonempty = bool(
        1 <= int(position[1]) <= int(position[2])
        and any(re.match(r"›[ \t]+\S", line) for line in lines[1:-3])
        and re.fullmatch(
            r"enter resume[ \t]+⌃a archive[ \t]+esc exit[ \t]+⌃c exit"
            r"[ \t]+tab focus sort/filter[ \t]+←/→ change option",
            lines[-2],
        )
        and re.fullmatch(
            r"⌃o comfortable view[ \t]+⌃t transcript[ \t]+⌃e expand[ \t]+↑/↓ browse",
            lines[-1],
        )
    )
    return bool(
        (wide or compact_nonempty or wide_archive_nonempty)
        and any(
            re.fullmatch(
                r"Filter:[ \t]+Cwd[ \t]+All[ \t]+Status:[ \t]+Active[ \t]+Archived"
                r"[ \t]+Sort:[ \t]+Updated[ \t]+Created",
                line,
            )
            for line in lines[1:-1]
        )
        and "Type to search" in lines
    )


def resume_readiness(text):
    """Called only after resume_selector matched the complete current menu."""
    title = list(re.finditer(r"(?m)^[ \t]*Resume a previous session[ \t]*$", text))[-1]
    prelude = text[: title.start()].rstrip()
    current = re.split(r"\n[ \t]*\n", prelude)[-1] if prelude else ""
    if re.search(r"(?m)^[ \t]*[•◦]\s+[^\n]*\([^\n]*esc to interrupt", current):
        return {
            "target": "codex",
            "ready": False,
            "state": "working",
            "reason": "current_progress_row",
        }
    return {
        "target": "codex",
        "ready": True,
        "state": "ready",
        "reason": "observed_codex_resume_selector",
    }


def unsupported_confirmation_frame(text):
    """A known permission heading is not an ordinary input composer.

    Inspect only the block immediately before the current composer, not quoted
    headings in older transcript output. Unrecognized footer rows are separately
    refused by the ordinary composer parser.
    """
    view = input_view("codex", text)
    if not view:
        return False
    prelude = text[: len(text) - len(view)].rstrip()
    current = re.split(r"\n[ \t]*\n", prelude)[-1] if prelude else ""
    return any(
        line.strip()
        in {
            "Approval required",
            "Would you like to run the following command?",
            "Would you like to make the following edits?",
            "Do you want to allow this action?",
        }
        for line in current.splitlines()
    )
