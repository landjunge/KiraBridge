"""Paste literal CLI input and, when requested, send exactly one guarded Return.

The durable session.input task owns this attempt. Agent work messages keep their
separate receipt/reply protocol; literal input never creates such a message.
"""

import itertools
import json
import re
import unicodedata
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError

from ._legacy_readiness import (
    CODEX_EDIT_HINT,
    codex_model_footer,
    display_text,
    input_view,
    stalled_goal_footer,
)


def _without_viewport_padding(suffix):
    """Discard only final whitespace-only display rows, not payload or footer text."""
    lines = suffix.split("\n")
    while lines and not lines[-1].strip(" \t"):
        lines.pop()
    return "\n".join(lines)


def _codex_renderer_suffix(suffix):
    """Pin footer rows while allowing Codex to show/hide its inline F2 badge."""
    rows = []
    for line in _without_viewport_padding(suffix).split("\n"):
        badge = re.fullmatch(r"([ \t]*GPT-\S+[^\n]*?)[ \t]+⚠ [0-9]+ warnings? · f2 to view", line)
        # Only the exact optional badge is decoration. The same model/path row
        # must remain, in order; no standalone or added footer row is discarded.
        rows.append(badge[1] if badge else line)
    return "\n".join(rows)


def _without_empty_composer_hint(suffix):
    """Codex hides this last shortcut row when the empty composer receives text."""
    rows = suffix.split("\n")
    if (
        len(rows) >= 2
        and rows[-1].lstrip(" \t") in {"← for agents · ? for shortcuts", CODEX_EDIT_HINT}
        and codex_model_footer(rows[-2].lstrip(" \t"))
    ):
        # Operate only on the already-separated, pre-paste footer. Never strip
        # hint-shaped payload continuations or newly added post-paste rows.
        return "\n".join(rows[:-1])
    return None


def _same_hint_warning_footer(before, after):
    """Bind the captured hint-to-warning transition, including its badge column.

    Codex 0.166 hides the empty-composer hint but keeps its warning on the
    same row. This is not permission to discard an added standalone row.
    """
    old = _without_viewport_padding(before).split("\n")
    new = _without_viewport_padding(after).split("\n")
    if (
        len(old) < 2
        or len(old) != len(new)
        or old[:-1] != new[:-1]
        or not codex_model_footer(old[-2].lstrip(" "))
    ):
        return False
    if stalled_goal_footer(old[1:], hint=True) and stalled_goal_footer(new[1:]):
        return True
    badge = r"(⚠ [1-9][0-9]* warnings? · f2 to view)"
    hint = re.fullmatch(r"([ ]*← for agents · \? for shortcuts[ ]+)" + badge, old[-1])
    warning = re.fullmatch(r"([ ]*)" + badge, new[-1])
    return bool(hint and warning and hint[2] == warning[2] and len(hint[1]) == len(warning[1]))


def _same_inline_hint_warning_footer(before, after):
    """Codex 0.167 hides this captured inline hint without moving its badge."""
    old = _without_viewport_padding(before).split("\n")
    new = _without_viewport_padding(after).split("\n")
    if len(old) != len(new):
        return False
    changed = 0
    for previous, current in zip(old, new, strict=True):
        if previous == current:
            continue
        match = re.fullmatch(
            r"([ ]*GPT-\S+[^\n]*?)( · ← f…[ ]+)(⚠ [1-9][0-9]* warnings? · f2 to view)",
            previous,
        )
        if match is None or current != match[1] + " " * len(match[2]) + match[3]:
            return False
        changed += 1
    return changed == 1


def _cwd_footer(suffix):
    rows = _without_viewport_padding(suffix).split("\n")
    found = []
    for index, row in enumerate(rows):
        badge = re.fullmatch(r"([ \t]*GPT-\S+[^\n]*?)[ \t]+⚠ [0-9]+ warnings? · f2 to view", row)
        base = badge[1] if badge else row
        model = re.fullmatch(r"([ \t]*GPT-[^·\n]+[ \t]+·[ \t]+)([^\n]+)", base)
        if model:
            found.append((index, model[1], model[2], badge is not None))
    return (rows, *found[0]) if len(found) == 1 else None


def _displays_cwd(display, cwd, home):
    spellings = [cwd]
    if home and (cwd == home or cwd.startswith(home + "/")):
        spellings.append("~" + cwd[len(home) :])
    return any(
        display == spelling
        or (
            display.endswith("…")
            and display.count("…") == 1
            and 0 < len(display) - 1 < len(spelling)
            and spelling.startswith(display[:-1])
        )
        for spelling in spellings
    )


def _same_bound_cwd_footer(before, after, cwd, home):
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return False
    old, new = _cwd_footer(before), _cwd_footer(after)
    if old is None or new is None:
        return False
    old_rows, old_index, old_model, old_path, old_badge = old
    new_rows, new_index, new_model, new_path, new_badge = new
    if (
        old_index != new_index
        or old_model != new_model
        or len(old_rows) != len(new_rows)
        or not old_badge
        or new_badge
        or not old_path.endswith("…")
        or not new_path.startswith(old_path[:-1])
        or any(old_rows[i] != new_rows[i] for i in range(len(old_rows)) if i != old_index)
    ):
        return False
    return _displays_cwd(old_path, cwd, home) and _displays_cwd(new_path, cwd, home)


# Most full logical-line ends whose blank-row / extra-space renderings are all enumerated.
MAX_FULL = 3


def codex_wrap_words(text):
    """A bounded forward-rendering specification, preserving every logical row.

    Spaces inside a row must be single ASCII separators. Empty logical rows are
    explicit; tabs, whitespace runs, edge spaces and complex graphemes require
    exact/collapsed verification instead. Never tokenize the observed screen.
    """
    if (
        not text
        or len(text) > 1000
        or any(
            (char.isspace() and char not in " \n")
            or (char != "\n" and unicodedata.category(char)[0] in {"C", "M"})
            or unicodedata.east_asian_width(char) in {"W", "F"}
            or ord(char) > 65535
            for char in text
        )
    ):
        return None
    lines = text.split("\n")
    if any(line != line.strip(" ") or "  " in line for line in lines):
        return None
    return [line.split(" ") if line else [] for line in lines]


def codex_wrap_variants(lines):
    """Preserve each literal hyphen and never invent a space after a soft break."""
    if not lines:
        return []
    variants = []
    # Codex can soft-wrap after the entire "-/" in a paired compound.
    # Preserve both punctuation marks and the older hyphen-only rendering.
    for pattern in (None, r"(?<=[^\W_]-)(?=[^\W_])", r"(?:(?<=[^\W_]-)|(?<=[^\W_]-/))(?=[^\W_])"):
        pieces = []
        for words in lines:
            row = []
            for index, word in enumerate(words):
                chunks = re.split(pattern, word) if pattern else [word]
                for part, chunk in enumerate(chunks):
                    row.append((" " if index and not part else "", chunk))
            pieces.append(row)
        if pieces not in variants:
            variants.append(pieces)
    return variants


def codex_wrapped_renderings(text, columns):
    """Forward-render logical newlines and softwraps using bound live geometry.

    Codex 0.166 reserves two prefix columns, one right margin, and optionally
    one scroll-indicator column. Only requested empty rows may use Terminal's
    one-cell padding representation. The entire resulting widget is compared.
    """
    words_by_line = codex_wrap_words(text)
    if type(columns) is not int or not 20 <= columns <= 4096 or words_by_line is None:
        return []
    results = []
    for pieces, width in itertools.product(
        codex_wrap_variants(words_by_line), (columns - 3, columns - 4)
    ):
        if any(len(chunk) >= width for row in pieces for _, chunk in row):
            continue
        parts, wrapped = [], False
        for row in pieces:
            logical = [""]
            for separator, chunk in row:
                if len(logical[-1]) + len(separator) + len(chunk) <= width:
                    logical[-1] += separator + chunk
                else:
                    logical.append(chunk)
                    wrapped = True
            parts.append(logical)
        # A logical line whose last row fills the width exactly: Codex shows either an
        # extra blank row or one extra ASCII space there, and its cell buffer cannot
        # tell which. Both are harmless for the content, so both renderings match.
        full = [i for i, logical in enumerate(parts) if len(logical[-1]) == width]
        choices = itertools.product((0, 1, 2), repeat=len(full)) if len(full) <= MAX_FULL else ()
        for choice in choices or [()]:
            rows = []
            for index, logical in enumerate(parts):
                logical = list(logical)
                code = choice[full.index(index)] if index in full and choice else 0
                if code == 2:
                    logical[-1] += " "
                rows.extend(logical)
                if code == 1:
                    rows.append("")
            if not wrapped and not any(choice):
                continue
            results.append("\n  ".join(rows))
            if "" in rows[1:]:
                results.append(
                    rows[0] + "".join("\n  " + row if row else "\n " for row in rows[1:])
                )
    return results


def _codex_cursor_words(text):
    words = codex_wrap_words(text)
    # textwrap's hyphen splitter and Unicode line-break opportunities can alter
    # word placement. Only classify Latin words with ordinary trailing sentence
    # punctuation here; the existing verifier still owns all other input forms.
    word = r"[A-Za-z0-9_À-ÖØ-öø-ÿ]+[.,:;!?]?"
    if words is None or any(not re.fullmatch(word, item) for line in words for item in line):
        return None
    return words


def codex_full_row_widths(text, columns):
    """Identify bounded logical-line ends that need an unprovable blank row.

    Codex 0.166 reserves an insertion row at a full logical-line end. Its cell
    buffer cannot distinguish that blank row from an additional ASCII space.
    Check both possible composer widths; geometry does not bind scrollbar state.
    Long words, hyphenation and other Unicode break forms remain outside this
    narrow classification; they gain no new verification or submission rights.
    """
    words_by_line = _codex_cursor_words(text)
    if type(columns) is not int or not 20 <= columns <= 4096 or words_by_line is None:
        return ()
    ambiguous = []
    for width in (columns - 3, columns - 4):
        if any(len(word) > width for words in words_by_line for word in words):
            continue
        for words in words_by_line:
            occupied = 0
            for word in words:
                if occupied and occupied + 1 + len(word) <= width:
                    occupied += 1 + len(word)
                else:
                    occupied = len(word)
            if occupied == width:
                ambiguous.append(width)
                break
    return tuple(ambiguous)


def codex_unverifiable_full_row_widths(text, columns):
    """Full-row widths whose blank-row/extra-space renderings cannot all be enumerated."""
    words_by_line = _codex_cursor_words(text)
    widths = codex_full_row_widths(text, columns)
    if not widths or words_by_line is None:
        return ()
    unverifiable = []
    for width in widths:
        full = 0
        for words in words_by_line:
            occupied = 0
            for word in words:
                if occupied and occupied + 1 + len(word) <= width:
                    occupied += 1 + len(word)
                else:
                    occupied = len(word)
            full += occupied == width
        # codex_wrapped_renderings skips a width holding a word as wide as the row.
        if full > MAX_FULL or any(len(word) >= width for w in words_by_line for word in w):
            unverifiable.append(width)
    return tuple(unverifiable)


async def check_codex_paste_geometry(
    sessions, target, binding, text, before, *, composer_only=False
):
    """Refuse a known unprovable representation before input, without widening verification."""
    words = _codex_cursor_words(text) if target == "codex" else None
    if words is None:
        return
    # A supported widget has at least 20 columns, hence at least 16 content
    # cells. Only a full word or more than MAX_FULL full logical line ends
    # could ever make the cursor preflight fail. The post-paste proof still
    # measures actual geometry and checks the complete widget.
    if sum(len(line) >= 16 for line in text.split("\n")) <= MAX_FULL and all(
        len(word) < 16 for line in words for word in line
    ):
        return
    selection = sessions.current_selection()
    if not selection or not isinstance(selection[2], dict):
        return
    columns = await sessions.terminal_app.input_columns(
        binding.pane_id,
        identity_guard=selection[2],
        expected_screen=before["text"],
        **({"composer_only": composer_only} if composer_only else {}),
    )
    # A full logical-line end renders either as a blank row or as one extra space; both
    # are accepted by the verifier. Refuse only when a width cannot be enumerated.
    widths = codex_unverifiable_full_row_widths(text, columns)
    if widths:
        failure = BridgeError(
            "visible_input_geometry_ambiguous",
            "Codex's current width produces an unprovable blank cursor row; no text was pasted",
        )
        failure.observation = {
            "target": target,
            "observed_columns": columns,
            "ambiguous_content_widths": widths,
            "terminal_input_attempted": False,
            "automatic_retry": False,
        }
        raise failure


def single_line_renderings(text, columns):
    """Compatibility API: this variant accepts only one logical payload line."""
    return [] if "\n" in text else codex_wrapped_renderings(text, columns)


def codex_payload_forms(text, columns=None):
    """Exact known representations; shared by native echo and final verification."""
    forms = [text, text.replace("\n", "\n  "), f"[Pasted Content {len(text)} chars]"]
    rows = text.split("\n")
    if any(row == "" for row in rows[1:-1]):
        forms.append(rows[0] + "".join("\n " if row == "" else "\n  " + row for row in rows[1:]))
    return forms + codex_wrapped_renderings(text, columns)


def _matching_codex_forms(content, text, columns, prefix):
    """Match Terminal's fixed-width cells without trimming any input or footer."""
    forms = codex_payload_forms(text, columns)
    yield from forms
    if not (type(columns) is int and 20 <= columns <= 4096 and codex_wrap_words(text)):
        return
    rendered = content.split("\n")
    for form in forms:
        rows = form.split("\n")
        if len(rows) > len(rendered):
            continue
        for index, row in enumerate(rows):
            width = columns - (prefix if index == 0 else 0)
            if len(row) > width or rendered[index] != row.ljust(width):
                break
        else:
            yield "\n".join(rendered[: len(rows)])


def insertion_observed(target, raw, text, before, *, cwd=None, home=None, columns=None):
    """Recognize the exact payload in the current widget, never a history match."""
    cleaned, controls = display_text(raw)
    previous, previous_controls = display_text(before)
    if controls or previous_controls:
        return False
    view = input_view(target, cleaned)
    previous_view = input_view(target, previous)
    if target == "codex":
        marker = re.match(r"[ \t]*› ?", view)
        previous_marker = re.match(r"[ \t]*› ?", previous_view)
        if marker is None or previous_marker is None:
            return False
        content = view[marker.end() :]
        # Pin the actual ready widget's suffix before pasting. Only explicitly
        # supported renderer decoration may change; a payload continuation
        # resembling GPT/status/navigation chrome must never be discarded.
        newline = previous_view.find("\n")
        suffix = previous_view[newline:] if newline >= 0 else ""
        before_variants = [suffix]
        without_hint = _without_empty_composer_hint(_without_viewport_padding(suffix))
        if without_hint is not None:
            # Preserve the original warning badge for the separately bound
            # CWD-reflow proof; normalization would erase its prerequisite.
            before_variants.append(without_hint)
        # Codex can collapse multiline pasted text. The empty pre-state,
        # clipboard transaction and exact count bind this view to this paste.
        expected_forms = _matching_codex_forms(content, text, columns, marker.end())
        for expected in expected_forms:
            if not content.startswith(expected):
                continue
            actual_suffix = content[len(expected) :]
            if actual_suffix and not actual_suffix.startswith("\n"):
                continue
            if _same_hint_warning_footer(suffix, actual_suffix) or _same_inline_hint_warning_footer(
                suffix, actual_suffix
            ):
                return True
            rendered_after = _codex_renderer_suffix(actual_suffix)
            for before_variant in before_variants:
                if rendered_after == _codex_renderer_suffix(before_variant):
                    return True
                if _same_bound_cwd_footer(
                    before_variant, actual_suffix, cwd, home or str(Path.home())
                ):
                    return True
        return False
    if target == "grok":
        from .grok_echo import insertion_observed as grok_insertion_observed

        if grok_insertion_observed(raw, text, before):
            return True
        # The fallback is for the old undecorated frame. A titled native
        # composer must prove its entire frame through the strict renderer.
        if not all(
            re.fullmatch(r"╭─*(?:╮)? *", frame.partition("\n")[0])
            for frame in (previous_view, view)
        ):
            return False
        marker = re.search(r"(?m)^[ \t]*│[ \t]*❯ ?", view)
        if marker is None:
            return False
        previous_bottom = re.search(r"(?m)^[ \t]*╰[─┴╯ \t]*$", previous_view)
        bottom = re.search(r"(?m)^[ \t]*╰[─┴╯ \t]*$", view)
        if (
            previous_bottom is None
            or bottom is None
            or view[bottom.start() :] != previous_view[previous_bottom.start() :]
        ):
            return False
        content = view[marker.end() : bottom.start()].removesuffix("\n")
        # Borders are display decoration, not user input. Keep all interior
        # characters, so an added or changed continuation cannot be submitted.
        lines = content.splitlines()
        normalized = "\n".join(re.sub(r"[ \t]*│[ \t]*$", "", line) for line in lines)
        return normalized == text
    return False


def _needs_cwd_proof(text):
    view = input_view("codex", text)
    newline = view.find("\n")
    footer = _cwd_footer(view[newline:]) if newline >= 0 else None
    return bool(
        footer
        and footer[-1]
        and footer[-2].startswith(("/", "~/"))
        and footer[-2].endswith("…")
        and footer[-2].count("…") == 1
    )


async def _task_cwd(sessions, binding):
    selection = sessions.current_selection()
    if (
        not selection
        or selection[0] != "codex"
        or selection[1] != binding
        or not isinstance(selection[2], dict)
        or binding.agent_pid not in selection[2]
    ):
        return None
    observe = getattr(sessions.terminal_app, "process_working_directory", None)
    if observe is None:
        return None
    try:
        return await observe(binding.agent_pid, expected_identity=selection[2][binding.agent_pid])
    except BridgeError as exc:
        if exc.code != "process_cwd_unavailable":
            raise
        return None


def canonical_codex_title(raw, cwd, title):
    """Recognize only the verified thread title on the final model footer."""
    if not title or not cwd or not Path(cwd).is_absolute():
        return raw
    view = input_view("codex", raw)
    if not view:
        return raw
    rows = view.split("\n")
    end = len(rows)
    while end and not rows[end - 1].strip():
        end -= 1
    if end and rows[end - 1].strip() in {
        "← for agents · ? for shortcuts",
        CODEX_EDIT_HINT,
        "← for agents · esc to interrupt",
        "tab to queue message",
    }:
        end -= 1
    for count in (1, 2):
        i = end - count
        if i < 2 or not re.fullmatch(" {20,4096}", rows[i - 1]):
            continue
        model = re.fullmatch(r"(  GPT-\S+ [^·\n]+ · )(.+?) · (.+)", rows[i])
        if (
            not model
            or not _displays_cwd(model[2], cwd, str(Path.home()))
            or model[2].endswith("…")
        ):
            continue
        shown = model[3]
        if count == 2:
            extra = rows[i + 1]
            if (
                not extra.startswith("  ")
                or len(rows[i]) + 1 + len(extra[2:].split(" ")[0]) <= len(rows[i - 1]) - 2
            ):
                continue
            shown += " " + extra[2:]
            if shown != title:
                continue
        elif shown != title and not (
            len(rows[i]) == len(rows[i - 1])
            and shown.endswith("…")
            and len(shown) > 1
            and title.startswith(shown[:-1])
            and len(title) >= len(shown)
        ):
            continue
        rows[i:end] = [model[1] + model[2] + " · " + title]
        return raw[: -len(view)] + "\n".join(rows)
    return raw


async def verified_title_frames(bridge, binding, *frames):
    """Resolve the current writer on demand. Never change the native key guard."""
    from kirabridge.platform_adapters.codex_metadata import read_thread_title

    if not any(re.search(r"(?m)^  GPT-.* · .* · .*\n  \S", frame) for frame in frames):
        return frames
    selection = bridge.sessions.current_selection()
    if not selection or selection[0] != "codex" or selection[1] != binding:
        return frames
    cwd = await _task_cwd(bridge.sessions, binding)
    if not cwd:
        return frames
    result = await bridge.visible_handoffs.codex_reply.prepare(
        binding,
        process_identity=bridge.sessions.terminal_app.process_identity,
        expected_identity=selection[2].get(binding.agent_pid),
        body="",
        cwd=cwd,
    )
    if result.get("state") != "ready":
        return frames
    cursor = result["cursor"]
    title = read_thread_title(cursor["path"], cursor["thread_id"])
    return tuple(canonical_codex_title(frame, cwd, title) for frame in frames)


def insertion_matches(target, before, after, text):
    """Prove a single literal insertion at any cursor position, including mid-draft."""
    from ._legacy_readiness import composer_field

    old, new = composer_field(target, before), composer_field(target, after)
    if old is None or new is None or not text or len(new) != len(old) + len(text):
        return False
    # Bound candidate cursor positions by both unchanged sides. A repeating
    # prefix may overlap the inserted text, so a greedy prefix alone is unsafe.
    end = next((i for i, char in enumerate(old) if new[i] != char), len(old))
    start = len(old)
    while start and old[start - 1] == new[start - 1 + len(text)]:
        start -= 1
    return new.find(text, start, end + len(text)) >= 0


# Shared by the last native key/paste guard and fresh echo. Preserve raw widget
# rows for the guard. Only the echo strips frame characters and terminal padding.
_NATIVE_FIELD = r"""
function widget(screen) {
 const status=new RegExp(__STATUS__, 'i');
 const modal=new RegExp(__DIALOG__, 'im');
 const rows=screen.replace(/\r\n/g,'\n').replace(/\x1b\[[0-9;:]*m/g,'')
     .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g,'').split('\n');
 if(rows.some(s=>/[\x00-\x08\x0b-\x1f\x7f]/.test(s)))return null;
 const last=re=>{for(let i=rows.length-1;i>=0;i--)if(re.test(rows[i]))return i;return -1;};
 const rule=/^[ \t]*─{3,}(?: [^─\n]{1,140} ─+)?[ \t]*$/;
 let start, end, field;
 if(kind==='claude'||kind==='qwen'){
   const prompt=kind==='claude'?/^\s*❯/:/^> /;
   if(kind==='qwen' && __INLINE_QWEN__){
     const n=last(/\S/);
     if(n>=3 && __QWEN_MODEL__.test(rows[n].trim())){
       const top=rows[n-3].trimStart(), line=rows[n-2].trimStart(), bottom=rows[n-1].trimStart();
       if(/^─{10,}$/.test(top)&&top.length===bottom.length&&/^> /.test(line)&&
          __QWEN_MODE__.test(bottom)&&!modal.test(rows[n])){
         const above=rows.slice(0,n-3).join('\n').trimEnd().split(/\n[ \t]*\n/).pop();
         if(modal.test(above))return null;
         return {raw:rows.slice(n-3,n+1),field:line.slice(2).replace(/ \u200b$/,'')};
       }
     }
   }
   start=last(prompt)-1;
   if(start<0||!rule.test(rows[start]))return null;
   end=start+2;
   while(end<rows.length&&!rule.test(rows[end]))end++;
   if(end===rows.length)return null;
   field=rows.slice(start+1,end).map((s,i)=>i?s.replace(/^  /,''):s.replace(prompt,''));
   if(kind==='claude')field[0]=field[0].replace(/^[  ]+/,'');
   end++;
 }else if(kind==='opencode'){
   end=last(/^ *╹▀{10,} *$/);
   start=end;
   while(start>0&&/^ *┃/.test(rows[start-1]))start--;
   if(end-start<4)return null;
   field=rows.slice(start+1,end-1).map(s=>s.replace(/^ *┃ */,'')).filter(s=>s.trim());
   end++;
 }else if(kind==='grok'){
   start=last(/^ *╭/); end=last(/^ *╰/);
   if(start<0||end<=start+1)return null;
   field=rows.slice(start+1,end).map(s=>s.replace(/^ *[│┃] */,'').replace(/[│┃] *$/,''));
   field[0]=field[0].replace(/^❯ ?/,''); end++;
 }else if(kind==='kiros'){
   start=last(/^kiros>(?: |$)/);
   if(start<0||rows.slice(start+1).some(s=>s.trim()))return null;
   end=start+1;
   field=[rows[start].replace(/^kiros> ?/,'')];
 }else if(kind==='codex'){
   start=last(/^[ \t]*[›»]/);
   if(start<0)return null;
   end=start+1;
   const model=rows.findIndex((s,i)=>i>start&&/^\s*(?:GPT-|gpt-)/.test(s));
   if(model>start+2&&!rows[model-1].trim()){
     while(end<model-1&&(/^ {0,2}$/.test(rows[end])||/^  \S/.test(rows[end]))&&
           !status.test(rows[end].trim())&&!modal.test(rows[end])&&
           !/^  (?:← |⚠|tab to queue message)/.test(rows[end]))end++;
   }
   if(end<rows.length&&/^  /.test(rows[end])&&status.test(rows[end].trim()))return null;
   field=rows.slice(start,end).map((s,i)=>i?s.slice(2):s.replace(/^[ \t]*[›»] ?/,''));
 }else return null;
 const pre=rows.slice(0,start).join('\n').trimEnd().split(/\n[ \t]*\n/).pop();
 const tail=rows.slice(end);
 const navigation=new RegExp(String.raw`^New activity · (?:(?:↓ )?Back to bottom · esc|`+
     String.raw`enter/esc latest(?: · \? shortcuts)?(?:[ \t]+⚠ \d+ warnings? · f2 to view)?)$`);
 const interactive=s=>kind!=='codex'||!navigation.test(s.trim());
 if(modal.test(pre.split('\n').filter(interactive).join('\n'))||
    modal.test(tail.filter(interactive).join('\n')))return null;
 const footer=tail.map(s=>s.trimEnd()).filter(s=>s.trim()&&!status.test(s.trim()))
     .map(s=>kind==='codex'&&(/^[ \t]*(?:GPT-|gpt-)/.test(s)||navigation.test(s.trim()))?
         s.replace(/[ \t]+⚠ \d+ warnings? · f2 to view$/,''):s);
 const content=field.map(s=>s.replace(/ \u200b$/,'').trimEnd()).join('\n');
 // Claude: background agents and counters tick below the composer all the time.
 const steady=kind!=='claude'?footer:footer.filter(s=>!(new RegExp(__AGENT__)).test(s))
     .map(s=>[s,s.trim().split(' · ')[0].replace(' (shift+tab to cycle)','')])
     .filter(([s,first])=>!(new RegExp(__VOLATILE__)).test(first))
     .map(([s,first])=>(new RegExp(__MODE__)).test(s)?first:s);
 return {raw:rows.slice(start,end),footer:steady,field:content};
}
"""


def _widget_source(target):
    from ._legacy_readiness import _DIALOG, STATUS_ROW
    from .claude import AGENT_ROW, MODE_ROW, VOLATILE_HINT

    if target in {"gemini", "copilot"}:
        from .extra_tui import field_source

        return field_source(target) + (
            "\nfunction widget(screen){const field=extraField(screen);"
            "return field===null?null:{field};}\n"
        )
    from .qwen import _INLINE_MODE, _MODEL

    source = _NATIVE_FIELD.replace("__INLINE_QWEN__", json.dumps(target == "qwen"))
    source = source.replace(
        "__QWEN_MODEL__", "new RegExp(" + json.dumps("^" + _MODEL.pattern + "$") + ")"
    )
    source = source.replace(
        "__QWEN_MODE__", "new RegExp(" + json.dumps("^" + _INLINE_MODE.pattern + "$") + ",'i')"
    )
    for marker, pattern in (
        ("__STATUS__", "^" + STATUS_ROW + "$"),
        ("__DIALOG__", _DIALOG.pattern),
        ("__AGENT__", AGENT_ROW),
        ("__VOLATILE__", VOLATILE_HINT),
        ("__MODE__", MODE_ROW),
    ):
        source = source.replace(marker, json.dumps(pattern))
    return source


def native_composer_guard(target, expected_screen, frame_expression):
    """Freeze the last input widget even when transcript and status lines repaint."""
    from . import adapter_for
    from ._legacy_readiness import composer_field

    if composer_field(target, expected_screen) is None:
        raise BridgeError("visible_target_unknown", "No current CLI composer")
    return (
        "\n{const kind="
        + json.dumps(adapter_for(target).name)
        + ";"
        + _widget_source(target)
        + "const expected=widget("
        + json.dumps(expected_screen)
        + ");"
        + "const current=widget("
        + frame_expression
        + ");"
        + "if(!expected||!current||JSON.stringify(current)!==JSON.stringify(expected))"
        + "throw Error('Selected terminal input changed');}\n"
    )


# A suggestion is one plain line. Pasted blocks and images are always the user's own.
_NEVER_SUGGESTED = r"\n|\[(?:Pasted text|Image) "


def replaced_suggestion(target, before, after, text):
    """Claude Code shows a predicted next prompt that reads exactly like a draft.

    Typed input survives a paste, a suggestion vanishes. So when the field held
    something before and now holds exactly the inserted text, nothing was typed there.
    """
    from ._legacy_readiness import composer_field
    from .claude import _compact, folded_paste

    if target not in {"claude", "local"}:
        return False
    old, new = composer_field(target, before), composer_field(target, after)
    if not old or not new or not _compact(text) or re.search(_NEVER_SUGGESTED, old):
        return False
    return _compact(new) == _compact(text) or folded_paste(new, text)


def native_paste_source(target, expected_screen, text):
    """Check a fresh insertion without matching output elsewhere on the screen."""
    from . import adapter_for
    from ._legacy_readiness import composer_field
    from .claude import _folded_counts

    adapter = adapter_for(target)
    draft = composer_field(target, expected_screen)
    if draft is None:
        raise BridgeError("visible_target_unknown", "No current CLI composer")
    if target == "kiros" and not draft:
        # A REPL echo may span rows that cannot safely be treated as an
        # editable widget. Verify this paste against the full requested line.
        return adapter.paste_source(text)
    special = (
        adapter.paste_source(text) if not draft and target not in {"gemini", "copilot"} else None
    )
    return (
        (special or "").replace("function observedPaste(", "function adapterEcho(")
        + "\nfunction observedPaste(before,after,columns){const kind="
        + json.dumps(adapter.name)
        + ";"
        + _widget_source(target)
        + "const a=widget(before), b=widget(after);if(!a||!b)return false;"
        + "const old="
        + json.dumps(draft)
        + ", added="
        + json.dumps(text)
        + ";"
        + "if(old&&old!==a.field)return false;"
        # See replaced_suggestion: a real draft survives a paste, a suggestion does not.
        + "if(old&&kind==='claude'&&!(new RegExp("
        + json.dumps(_NEVER_SUGGESTED)
        + ")).test(old)){const c=s=>s.replace(/\\s+/g,'');"
        + "const m=/^\\[Pastedtext#\\d+(?:\\+(\\d+)lines?)?\\]$/.exec(c(b.field));"
        + "if(c(b.field)===c(added)||m&&"
        + json.dumps(sorted(_folded_counts(text)))
        + ".includes(m[1]===undefined?0:Number(m[1])))return true;}"
        + "let i=0;while(i<old.length&&old[i]===b.field[i])i++;"
        + "let j=old.length;while(j&&old[j-1]===b.field[j-1+added.length])j--;"
        + "if(b.field.length===old.length+added.length&&"
        + "b.field.slice(j,i+added.length).includes(added))return true;"
        + ("return adapterEcho(before,after,columns);" if special else "return false;")
        + "}\n"
    )
