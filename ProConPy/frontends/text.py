"""The text adapter: a Screen as lines of text, and an intent from a line of text.

It shows the same screen as any other adapter: the overview, the folded cards as summaries,
the open card with its fields, tool panel, message and prompt, and the status line. Since
text has no style, an option is marked by brackets: [x] the value, (x) a valid option, ~x~ an
option that is not valid, and (x?) one the solver did not decide. Tests and scripts use it to
read screens without a toolkit, e.g., print("\\n".join(render(screen))).

A line of text names an intent and its arguments, as in a shell, e.g., set cores 4, pick
mode simple, button Physics reopen, run Build run, search preset "p1 p2", preset Physics
fast, group Trio A.
"""

import shlex
from types import MappingProxyType

from .controller import Intent
from .screen import BUTTONS, CHECKBOX_LIST, DROPDOWN, MATRIX, OPTION_TABLE, STEP_TITLES
from .theme import MARKS

#: The words of the intents: the Intent method that each word names, the fewest and the most
#: arguments that a line gives it, and the arguments that the word adds after those, e.g.,
#: "confirm Build" is "button Build confirm".
WORDS = MappingProxyType({
    "start": ("start", 0, 0), "set": ("set", 2, 2), "pick": ("pick", 2, 2),
    "toggle": ("toggle", 2, 2), "apply": ("apply", 1, 1), "search": ("search", 1, 2),
    "page": ("page", 1, 1), "unavailable": ("unavailable", 1, 1),
    "explain": ("explain", 2, 2), "button": ("button", 2, 2), "run": ("run_tool", 2, 2),
    "cancel": ("cancel_tool", 1, 1), "confirm": ("button", 1, 1, "confirm"),
    "show": ("show", 1, 1), "level": ("log_level", 1, 1), "preset": ("preset", 2, 2),
    "group": ("show_group", 2, 2)})


def parse(line):
    """Return the intent that a line of text names.

    Raise ValueError if the line names no intent.

    Parameters
    ----------
    line : str
        The line, e.g., "pick mode simple".
    """
    words = shlex.split(line)
    if not words or words[0] not in WORDS:
        raise ValueError(f"{line!r} is not an intent. The intents are: {', '.join(WORDS)}.")
    word, args = words[0], words[1:]
    method, least, most, *given = WORDS[word]
    if not least <= len(args) <= most:
        raise ValueError(f"{word} takes {least if least == most else f'{least} to {most}'} "
                         f"arguments, not {len(args)}.")
    return getattr(Intent, method)(*args, *given)


def do(controller, line):
    """Do the intent of a line, and return the lines of the next screen and the outcome."""
    screen, outcome = controller.handle(parse(line))
    return render(screen), outcome


def render(screen):
    """Return the lines of text of a screen."""
    lines = [f"{screen.title or 'Session'}    {_status(screen.status_line)}".rstrip()]
    if screen.view == "help":
        lines += screen.help.splitlines()
        lines.append(f"Log (level {screen.log_level}):")
        for record in screen.log:
            lines.append(f"  {record.time} {record.level} {record.logger}: {record.message}")
        return lines
    if screen.phase != "ready":
        return lines + _startup(screen)
    lines.append("  ".join(_entry(e) for e in screen.overview))
    shown = ()
    for card in screen.cards:
        for depth, heading in enumerate(card.headings):
            if shown[:depth + 1] != card.headings[:depth + 1]:
                lines.append(f"  {heading}")
        shown = card.headings
        indent = "  " if card.headings else ""
        lines.extend(indent + line for line in _card(card))
    if not any(card.state == "active" for card in screen.cards):
        lines.append("All stages are closed.")
    return lines


def _status(status):
    """Return the text of the status line."""
    counts = []
    if status.warnings:
        counts.append(f"{status.warnings} warning{'s' * (status.warnings > 1)}")
    if status.errors:
        counts.append(f"{status.errors} error{'s' * (status.errors > 1)}")
    return " | ".join([status.text] + counts) if status.text or counts else ""


def _startup(screen):
    """Return the lines of the startup panel: the phases, once the user has started."""
    lines = [f"Startup ({screen.phase}):"]
    for phase in screen.startup.phases if screen.phase != "welcome" else ():
        seconds = f" {phase.seconds:.2f} s" if phase.seconds is not None else ""
        lines.append(f"  {phase.mark} {phase.name}{seconds}")
    if screen.startup.failed:
        lines.append(f"  ! {screen.startup.failed} failed: {screen.startup.message}")
    return lines


def _entry(entry):
    """Return the text of an overview entry."""
    text = f"{MARKS[entry.state]} {entry.title}"
    return f"{text}: {entry.summary}" if entry.summary else text


def _buttons(buttons):
    """Return the text of buttons, a disabled one with a dash."""
    return " ".join(f"[{b.label}]" if b.enabled else f"[{b.label} -]" for b in buttons)


def _message(message):
    """Return the line of a message."""
    mark = {"error": "!", "warning": "*"}.get(message.level, "-")
    return f"{mark} {message.text}"


def _card(card):
    """Return the lines of a stage card: a line for a folded one, and all of an open one."""
    if not card.focus:
        title = card.title if card.state == "closed" else \
            f"{STEP_TITLES['active']}: {card.title}"
        summary = f": {card.summary}" if card.summary else ""
        lines = [f"{MARKS[card.state]} {title}{summary}  {_buttons(card.buttons)}"
                 + ("  (just completed)" if card.just_closed else "")]
    else:
        progress = f"  ({card.progress_text})" if card.progress_text else ""
        title = f"{STEP_TITLES['closed']}: {card.title}" if card.state == "closed" else \
            card.title
        lines = [f"┃ {title}{progress}  {_buttons(card.buttons)}".rstrip()]
        if card.description:
            lines.append(f"┃ {card.description}")
        if card.presets:
            lines.append("┃ Start from: " + " ".join(f"[{p.label}]" for p in card.presets))
        if card.group:
            lines.append(f"┃ Shown group: {card.group}")
        if card.diagram is not None and card.diagram.caption:
            caption = "".join(segment.text for segment in card.diagram.caption)
            lines.append(f"┃ {card.diagram.caption_label}: {caption}")
        for field in card.fields:
            lines.extend(f"┃ {line}" for line in _field(field))
        if card.tool is not None:
            lines.extend(f"┃ {line}" for line in _tool(card.tool))
    if card.message is not None:
        lines.append(f"┃ {_message(card.message)}")
    if card.prompt is not None:
        lines.append(f"┃ ? {card.prompt.text}  {_buttons(card.prompt.buttons)}")
    return lines


def _option(row):
    """Return the text of an option."""
    if row.selected:
        return f"[{row.text}]"
    if row.valid is False:
        return f"~{row.text}~"
    return f"({row.text}?)" if row.valid is None else f"({row.text})"


def _field(field):
    """Return the lines of a field."""
    label = f"{field.group}: {field.label}" if field.group else field.label
    if field.kind == BUTTONS:
        lines = [f"{label}: {' '.join(_option(r) for r in field.options)}"]
    elif field.kind in (OPTION_TABLE, DROPDOWN, CHECKBOX_LIST):
        lines = [f"{label}: {field.text or '(none)'}"]
        if field.search or field.counts:
            lines.append(f"  search {field.search!r}: {field.counts or 'all shown'}")
        for row in field.options:
            tick = (f"[{'x' if row.ticked else ' '}] " if field.kind == CHECKBOX_LIST else "")
            text = f"  {tick}{_option(row)}"
            lines.append(f"{text}  {row.description}".rstrip())
            if row.reason:
                lines.append(f"      {row.reason}")
        apply = field.apply
        if apply is not None:
            state = "[Apply]" if apply.allowed else "[Apply -]"
            lines.append(f"  {state} {apply.changes} change(s) {apply.reason}".rstrip())
    elif field.kind == MATRIX:
        lines = [f"{label}: {' '.join(field.columns)}"]
        lines.extend(f"  {row}: {' '.join(cells)}" for row, cells in zip(field.rows, field.cells))
    else:
        lines = [f"{label}: [{field.text}]"]
    if field.hint:
        lines[0] += f"  ({field.hint})"
    if field.implied:
        lines[0] += f"  implied: {field.implied}"
    if field.suggested:
        lines[0] += f"  suggested: {field.suggested}"
    if field.message is not None:
        lines.append(_message(field.message))
    return lines


def _tool(tool):
    """Return the lines of a tool's fields, then of its panel."""
    lines = [line for field in tool.fields for line in _field(field)]
    lines.append(f"{tool.title} ({tool.state})  {_buttons(tool.actions)}")
    lines.extend(f"  | {line}" for line in tool.log)
    if tool.result:
        lines.append(f"  {'ok' if tool.result_ok else 'not ok'}: {tool.result}")
    lines.extend(f"  link: {text}: {path}" for text, path in tool.links)
    if tool.can_cancel:
        lines.append("  [Cancel]")
    return lines
