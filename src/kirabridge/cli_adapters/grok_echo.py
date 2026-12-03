"""Exact single-row Grok paste proof; preserves boxed footer and all adjacent rows."""

import json
import re

from ._legacy_readiness import GROK_PLACEHOLDERS, display_text, input_view

# Grok Build 1.0.94 paints one manually pinned title in the top border.
_LABEL_CELL = r"[^╭╮╰╯│┃─\x00-\x1f\x7f]"
_LABEL_EDGE = r"[^ ╭╮╰╯│┃─\x00-\x1f\x7f]"
_TITLE_BORDER = rf"╭─+ ({_LABEL_EDGE}(?:{_LABEL_CELL}*{_LABEL_EDGE})?) ─╮ *"
_FOOTER_BORDER = rf" *╰─+ {_LABEL_CELL}+ ─╯ *"
_IDLE_SHORTCUTS = r"( *)(Shift\+Tab:mode  │  Ctrl\+x:shortcuts)( *)"
_DRAFT_SHORTCUT_PREFIX = "Enter:send  │  Opt+Enter:newline  │  "


def single_line_payload(text):
    # Padding and payload edge spaces are visually indistinguishable.
    return bool(text and text == text.strip(" ") and re.fullmatch(r"[ -~]+", text))


def _compact(text):
    return re.sub(r"[\s\u00a0]+", "", text)


def _placeholder(text):
    """An empty composer, including Grok's rendered placeholder text."""
    compact = _compact(text)
    return not compact or compact in {_compact(item) for item in GROK_PLACEHOLDERS}


def verifiable_payload(text):
    # Edge spaces are invisible padding in the one-row exact comparison (single_line_payload
    # still refuses them there), but the composer-cell comparison ignores all whitespace
    # and proves every visible character. Indented code is therefore verifiable as long as
    # it holds visible content.
    return bool(
        text
        and (text == text.strip(" ") or _compact(text))
        and not re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text)
    )


def single_row_capacity(raw):
    cleaned, controls = display_text(raw)
    rows = input_view("grok", cleaned).splitlines()
    if controls or len(rows) < 3 or not re.fullmatch(r"╭─+╮ *", rows[0]):
        return None
    match = re.fullmatch(r" *│ *❯ (.*?)│ *", rows[1])
    if (
        match is None
        or not _placeholder(match[1])
        or not re.fullmatch(r" *╰─+ Grok [^\n]+ ─╯ *", rows[2])
    ):
        return None
    return len(match[1])


def _box(view):
    lines = view.splitlines()
    if len(lines) < 3 or not re.fullmatch(r"╭─+╮ *", lines[0]):
        return None
    end = next(
        (index for index, line in enumerate(lines) if index and re.match(r" *╰", line)),
        None,
    )
    if end is None or end < 2 or not re.fullmatch(r" *╰─+ .*─╯ *", lines[end]):
        return None
    return lines[: end + 1], lines[end + 1 :]


def _composer_cells(box):
    cells = []
    for index, line in enumerate(box[1:-1]):
        match = re.fullmatch(r" *│(.*)│ *", line)
        if match is None:
            return None
        cell = match.group(1)
        if index == 0:
            if not re.match(r" *❯ ", cell):
                return None
            cell = re.sub(r"^ *❯ ", "", cell, count=1)
        cells.append(cell)
    return cells


def _titled_paste_matches(lines, text, after):
    """Prove the literal single-row draft and the native shortcut-only transition."""
    title = re.fullmatch(_TITLE_BORDER + r"\n", lines[0])
    if (
        title is None
        or title[1] == "Stashed"
        or not single_line_payload(text)
        or len(lines) < 5
        or not re.fullmatch(_FOOTER_BORDER + r"\n", lines[2])
        or not re.fullmatch(r" *\n", lines[3])
    ):
        return False
    cells = re.fullmatch(r"( *│ *❯ )(.*?)(│ *\n)", lines[1])
    shortcuts = re.fullmatch(_IDLE_SHORTCUTS + r"(\n?)", lines[4])
    if (
        cells is None
        or len(text) > len(cells[2])
        or not re.fullmatch(r" *", cells[2])
        or shortcuts is None
    ):
        return False
    indent, keys, padding, newline = shortcuts.groups()
    if padding:
        # Apple Terminal's tab.history() returns full-width cells. The new
        # shortcut occupies exactly as many trailing cells as it adds.
        width = len(lines[1]) - 1
        prefix_width = len(_DRAFT_SHORTCUT_PREFIX)
        if (
            len(lines[2]) != width + 1
            or lines[3] != " " * width + "\n"
            or len(lines[4]) - len(newline) != width
            or len(padding) < prefix_width
        ):
            return False
        padding = padding[prefix_width:]
    elif lines[3] != "\n":
        return False
    lines[1] = cells[1] + text.ljust(len(cells[2])) + cells[3]
    lines[4] = indent + _DRAFT_SHORTCUT_PREFIX + keys + padding + newline
    return after == "".join(lines)


def insertion_observed(raw, text, before):
    if not verifiable_payload(text):
        return False
    previous, old_controls = display_text(before)
    current, controls = display_text(raw)
    if controls or old_controls:
        return False
    old, new = input_view("grok", previous), input_view("grok", current)
    lines = old.splitlines(keepends=True)
    if len(lines) < 3:
        return False
    if not re.fullmatch(r"╭─+╮ *\n", lines[0]):
        return _titled_paste_matches(lines, text, new)
    match = re.fullmatch(r"( *│ *❯ )(.*?)(│ *\n)", lines[1])
    if (
        match is not None
        and len(text) <= len(match[2])
        and _placeholder(match[2])
        and re.fullmatch(r" *╰[^\n]*╯ *(?:\n)?", lines[2])
    ):
        # Replace only the known empty/placeholder body cells. The same
        # title-bearing bottom border, shortcut rows, padding, and top border
        # must remain byte-for-byte. The empty placeholder leaves the cell
        # layout intact, so the inserted text keeps the same right border.
        start = len(lines[0]) + match.start(2)
        padded = text + " " * (len(match[2]) - len(text))
        expected = old[:start] + padded + old[start + len(match[2]) :]
        if new == expected:
            return True
    # Longer and multiline text is proven only from the composer cells. Text
    # above the box, including older quoted work, does not count.
    old_box, old_tail = _box(old) or (None, None)
    new_box, new_tail = _box(new) or (None, None)
    if old_box is None or new_box is None or old_tail != new_tail:
        return False
    if old_box[0] != new_box[0] or old_box[-1] != new_box[-1]:
        return False
    old_cells, new_cells = _composer_cells(old_box), _composer_cells(new_box)
    if old_cells is None or new_cells is None or not _placeholder("".join(old_cells)):
        return False
    return _compact("".join(new_cells)) == _compact(text)


def _paste_helpers(text):
    return (
        "const boxContent=s=>{const i=s.lastIndexOf('╭'); if(i<0)return '';"
        "const rows=s.slice(i).split('\\n');"
        "const end=rows.findIndex((row,index)=>index&&/^ *╰/.test(row));"
        "if(end<2)return '';"
        "return rows.slice(1,end).map((row,index)=>{"
        "let cell=row.replace(/^ *│/,'').replace(/│ *$/,'');"
        "if(index===0)cell=cell.replace(/^\\s*❯ ?/,'');"
        "return cell;}).join('');};"
        "const compact=s=>s.replace(/[\\s\\u00a0]/g,'');"
        "const placeholders=" + json.dumps([_compact(item) for item in GROK_PLACEHOLDERS]) + ";"
        "const emptyContent=s=>{const c=compact(s);"
        "return c.length===0||placeholders.includes(c);};"
        "const payload=compact(" + json.dumps(text) + ");"
    )


def _titled_paste_source():
    patterns = [
        f"new RegExp({json.dumps('^' + pattern + '$')})"
        for pattern in (_TITLE_BORDER, _FOOTER_BORDER, _IDLE_SHORTCUTS)
    ]
    return (
        "const [titlePattern,footerPattern,shortcutsPattern]=[" + ",".join(patterns) + "];"
        "const title=titlePattern.exec(rows[0]);"
        "if(!/^╭─+╮ *$/.test(rows[0])){"
        "if(!title||title[1]==='Stashed'||rows.length<5||"
        "!footerPattern.test(rows[2])||!/^ *$/.test(rows[3])||"
        r"/[\x00-\x08\x0b-\x1f\x7f]/.test(before+after))return false;"
        "const titledCells=/^( *│ *❯ )(.*?)(│ *)$/.exec(rows[1]);"
        "const shortcut=shortcutsPattern.exec(rows[4]);"
        "if(!titledCells||!shortcut||rawPayload.length>titledCells[2].length||"
        "!/^ *$/.test(titledCells[2]))return false;"
        "const prefix=" + json.dumps(_DRAFT_SHORTCUT_PREFIX) + ";"
        "let padding=shortcut[3];"
        "if(padding.length){"
        "const width=rows[1].length;"
        "if(rows[2].length!==width||rows[3]!==' '.repeat(width)||"
        "rows[4].length!==width||padding.length<prefix.length)return false;"
        "padding=padding.slice(prefix.length);}"
        "else if(rows[3]!=='')return false;"
        "rows[1]=titledCells[1]+rawPayload.padEnd(titledCells[2].length,' ')+titledCells[3];"
        "rows[4]=shortcut[1]+prefix+shortcut[2]+padding;"
        "return current===rows.join('\\n');}"
    )


def paste_source(text):
    if not verifiable_payload(text):
        return None
    if not single_line_payload(text):
        return (
            "\nfunction observedPaste(before, after) {"
            + _paste_helpers(text)
            + "const old=compact(boxContent(before)), current=compact(boxContent(after));"
            "return payload.length>0 && emptyContent(old) && current===payload;}\n"
        )
    return (
        "\nfunction observedPaste(before, after) {"
        + _paste_helpers(text)
        + "const oldStart=before.lastIndexOf('╭'), newStart=after.lastIndexOf('╭');"
        "if(oldStart<0||newStart<0) return false;"
        "const old=before.slice(oldStart), current=after.slice(newStart);"
        "const rows=old.split('\\n');"
        "if(rows.length<3)return false;"
        "const rawPayload="
        + json.dumps(text)
        + ";"
        + _titled_paste_source()
        + "if(!/^ *╰[^\\n]*╯ *$/.test(rows[2]))return false;"
        "const match=/^( *│ *❯ )(.*?)(│ *)$/.exec(rows[1]);"
        "if(match&&rawPayload.length<=match[2].length){"
        "const cells=match[2], text=cells.trim();"
        "if(text!==''&&!" + json.dumps(list(GROK_PLACEHOLDERS)) + ".includes(text))return false;"
        "const start=rows[0].length+1+match[1].length;"
        "const padded=rawPayload+' '.repeat(cells.length-rawPayload.length);"
        "return current===old.slice(0,start)+padded+old.slice(start+cells.length);}"
        # A payload longer than one row wraps in the box. The exact payload is
        # proven from the composer cells; the whole-widget check above remains
        # authoritative for the single-row case.
        "const oldContent=compact(boxContent(before)), newContent=compact(boxContent(after));"
        "return payload.length>0 && emptyContent(oldContent) && newContent===payload;}\n"
    )
