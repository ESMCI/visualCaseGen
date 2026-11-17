"""What a frontend shows of a session, as plain data, and the hooks an application fills to say
how its variables and stages look.

A Screen is everything a user can see at one moment:
 - the startup panel, while the session starts or if it failed to start.
 - the overview: one entry per closed or active stage, in the order of the pipeline, and the
   remaining top-level stages as upcoming. Skipped stages are not shown.
 - the stage cards, one per closed or active stage. One card is open: the one with the focus,
   with its fields, buttons, tool panel, message and prompt. The others are folded, i.e., a
   line with the stage's summary.
 - the status line, the log and the view (the stages, or the help with the log). A frontend
   may leave out the status line: the cards show the outcome of each intent.
Every part is a frozen dataclass of plain values, so a frontend can compare two screens part by
part and redraw only what changed, and a screen can be written as JSON. The texts that a
frontend shows of a part's numbers, e.g., "2 of 7 set, 4 implied", are parts of the screen too
(StageCard.progress_text, Field.counts, Phase.mark), so that the frontends word them alike.

A Presentation says how an application shows its variables and stages: the kind of field of
each variable, its label and hint, the titles and descriptions of the stages, the headings of
the branches of a Choice, the descriptions of options, the summaries of closed stages and the
values a frontend computes as defaults. It may also give the categories of options, e.g.,
kinds of models, a diagram of a stage whose fields come in groups, and presets that a stage
can start from. Its defaults come from the spec alone, e.g., a OneOfVar with a few values is
shown as buttons, so any spec has a GUI.
"""

from dataclasses import dataclass, field
from types import MappingProxyType

from ProConPy.kernel.spec import BoolVar, NumericVar, OneOfVar, SomeOfVar

#: The kinds of fields. buttons, dropdown and option table choose one value, the checkbox
#: list chooses a set, and the others take text.
BUTTONS, DROPDOWN, OPTION_TABLE, CHECKBOX_LIST = "buttons", "dropdown", "option table", \
    "checkbox list"
TEXT, NUMBER, PATH, MATRIX = "text", "number", "path", "matrix"

#: The number of options a long list shows until the user asks for all of them.
PAGE = 16

#: The most values of a OneOfVar that buttons show; a longer list is an option table.
MAX_BUTTONS = 6

#: The words before the title of an open card, and of the active stage's folded card, by the
#: stage's state.
STEP_TITLES = MappingProxyType({"closed": "Finished step", "active": "Current step"})

#: The marks of the startup phases, by their states.
PHASE_MARKS = MappingProxyType({"done": "✓", "failed": "✗", "running": "…", "waiting": "·"})


@dataclass(frozen=True)
class FieldSpec:
    """How an application shows a variable.

    It consists of the kind of field (None: from the declaration), the label (None: the
    variable's label or name), a hint, e.g., the unit, and the group, e.g., one part of a
    system: a card whose fields all have groups shows one group at a time. A path field also
    has what it picks ("new" for a new file or folder, "existing" for an existing file), the
    folder a file explorer starts in, and a pattern of the file names it shows, e.g., "*.nc".
    A field whose options have categories (see Presentation.option_categories) shows those
    without one first, under others_label, e.g., "Wildcard", or without a heading if it is "".
    """

    kind: str | None = None
    label: str | None = None
    hint: str = ""
    group: str | None = None
    path: str | None = None
    folder: str | None = None
    pattern: str | None = None
    others_label: str = ""


class Presentation:
    """The hooks an application fills. Each method has a default that uses the spec alone."""

    def field(self, session, name):
        """Return the FieldSpec of a variable."""
        return FieldSpec()

    def stage_text(self, session, stage):
        """Return the title and the description of a stage."""
        return stage, ""

    def heading(self, stage):
        """Return the heading of the branch that starts with a stage, or None."""
        return None

    def descriptions(self, session, name):
        """Return the description of each option of a variable, by option."""
        return {}

    def hidden(self, session, name):
        """Return the options of a variable that are never shown, unless one is the value,
        e.g., options that no user would choose."""
        return frozenset()

    def summary(self, session, stage):
        """Return the summary of a closed stage, or None for the default: its values."""
        return None

    def categories(self):
        """Return the categories of options (see Category), e.g., kinds of models, in the
        order in which a frontend tells them apart, e.g., from the strongest color to the
        weakest. A frontend may tell only a few apart, e.g., three."""
        return ()

    def option_categories(self, session, name):
        """Return the name of the category of each option of a variable that has one, by
        option, e.g., the kind of each model. A frontend may group the options by category."""
        return {}

    def diagram(self, session, stage):
        """Return the Diagram of a stage whose fields come in groups, or None to choose the
        group to show by its name."""
        return None

    def presets(self, session, stage):
        """Return the Presets that the active stage offers to start from."""
        return ()

    def suggestions(self, session, stage):
        """Return the values, as text by variable name, that a frontend suggests for a
        stage's variables, e.g., a file found from earlier choices. A field shows its
        suggestion while its variable has no value, and the user takes it with one click."""
        return {}

    def complete_text(self, session):
        """Return the text of the prompt shown once all stages are complete. It offers Start
        over, and says that returning to an earlier stage lets the user change it."""
        return ("All stages are complete. Start over clears all choices, to begin a new "
                "configuration. Alternatively, return to an earlier stage to make a new version "
                "of this configuration, with changes from that stage onwards.")


def hides_unavailable(kind, total):
    """Return True if a field of a kind with total options hides the options that are not
    valid: a dropdown, an option table, and a checkbox list longer than a page."""
    return kind in (DROPDOWN, OPTION_TABLE) or (kind == CHECKBOX_LIST and total > PAGE)


def default_kind(variable):
    """Return the kind of field of a variable from its declaration alone."""
    if isinstance(variable, SomeOfVar):
        return CHECKBOX_LIST
    if isinstance(variable, BoolVar):
        return BUTTONS
    if isinstance(variable, OneOfVar):
        return BUTTONS if len(variable.values) <= MAX_BUTTONS else OPTION_TABLE
    if isinstance(variable, NumericVar):
        return NUMBER
    return TEXT


def matches(text, search):
    """Return True if a text matches a search, as an option list filters its options.

    The search consists of words. A word in double quotes must occur in the text, and of the
    other words at least one must occur, both without regard to case. For example, "red
    \"wide\"" matches the texts that contain wide and red.
    """
    parts = search.lower().split('"')
    exact = [word for word in parts[1::2] if word.strip()]
    others = [word for word in " ".join(parts[0::2]).split() if word]
    text = text.lower()
    return (all(word in text for word in exact)
            and (not others or any(word in text for word in others)))


def cell_name(name, row, column):
    """Return the name by which set(name, text) changes a cell of a matrix field: the field's
    name, the row's name and the column's number from 1, e.g., "table/r1/2"."""
    return f"{name}/{row}/{column}"


@dataclass(frozen=True, kw_only=True)
class OptionRow:
    """An option of a field: its text and description, its validity (True, False, or None if
    not decided), whether it is the value, whether it is ticked in a checkbox list, why it is
    not valid, once the user has asked, and its category, e.g., the kind of model it is, or ""
    (see Presentation.option_categories)."""

    text: str
    description: str = ""
    valid: bool | None = True
    selected: bool = False
    ticked: bool = False
    reason: str | None = None
    category: str = ""


#: The links of a node to the hub of a diagram (see Category.link).
LINKS = ("both", "in", "none")


@dataclass(frozen=True)
class Category:
    """A category of options, e.g., a kind of model: its name, its label and description,
    e.g., above a column of its options, and how a node of its category is linked to the hub
    of a diagram, one of LINKS: "both" (two ways), "in" (from the node to the hub) or "none"
    (see Presentation.categories)."""

    name: str
    label: str
    description: str = ""
    link: str = "both"

    def __post_init__(self):
        if self.link not in LINKS:
            raise ValueError(f"The link {self.link!r} of category {self.name!r} is not one of "
                             f"{LINKS}.")


@dataclass(frozen=True)
class Node:
    """A node of a diagram, which stands for the fields of one group. It shows its title and
    the text of its value ("" while it has none), the choice that the stage makes. It also has
    the group, its category ("" without one), a hint, and the prompt above the group's fields
    when they are shown, e.g., "Choose the size:", or "" for the title and the field's label.
    A node shows only what the application gives it, i.e., values of the session's
    configuration, never an implied value that the session has not set."""

    group: str
    title: str
    value: str = ""
    category: str = ""
    hint: str = ""
    prompt: str = ""


@dataclass(frozen=True)
class Segment:
    """A part of a diagram's caption: its text, its category ("" without one), and whether it
    stands for a value that is not chosen yet."""

    text: str
    category: str = ""
    unset: bool = False


@dataclass(frozen=True)
class Diagram:
    """A diagram of a stage whose fields come in groups that all connect through one shared
    part, the hub, e.g., the parts of a system that exchange data through a central one. Each
    group is a node, in the order of the nodes, linked to the hub as its category says (see
    Category): both ways, into the hub, or not at all. A stage whose groups do not share such
    a part has no use for it. The caption, e.g., a name built from the values, is a line of
    segments under the diagram, after its label; an empty caption is not shown.

    A frontend shows the fields of one group at a time (see StageCard.group), next to the
    diagram, and the user clicks a node to show its group's."""

    hub: str
    nodes: tuple
    hub_detail: str = ""
    caption_label: str = ""
    caption: tuple = ()


@dataclass(frozen=True)
class Preset:
    """A set of values that the user can start a stage from, e.g., the models of a common
    configuration: its name, its label, a description, and the values, as (variable, option
    text) pairs, in the order they are set."""

    name: str
    label: str
    description: str = ""
    values: tuple = ()


@dataclass(frozen=True)
class Message:
    """A message: its level ("info", "warning" or "error"), its text, and details, e.g., a
    traceback for an issue report."""

    level: str
    text: str
    details: str | None = None


@dataclass(frozen=True)
class Apply:
    """What Apply would do to a checkbox list whose ticks differ from its value: the number of
    options ticked, the number of options whose tick differs from the value, whether the
    session accepts the ticked options, why not, the option that the user ticked last of
    those still ticked, or "", e.g., for a frontend to put the Apply button next to it, and
    the level of the reason as a message: "error" for ticks that conflict, "info" for a hint,
    e.g., that no option is ticked."""

    ticked: int
    changes: int
    allowed: bool
    reason: str = ""
    last: str = ""
    level: str = "error"


@dataclass(frozen=True, kw_only=True)
class Field:
    """A field of an open stage card or of a tool's panel.

    Its attributes come in groups, by the kinds of fields that use them:
     - all fields: name, kind, label, hint, group and others_label (see FieldSpec); text,
       the text of the value, or "" without a value; editable, True if the user can change
       it now; and message, a Message about this field, or None. After a refused change,
       text is still the value's text, so a widget shows the value again; the message says
       what was refused.
     - lists, i.e., buttons, dropdowns, option tables and checkbox lists: options, the
       OptionRows that the search, the paging and the hiding of unavailable options leave;
       search, the search text; total, the number of options that match the search; and
       unavailable, in a list that hides the options that are not valid (see
       hides_unavailable), the number of them that match the search, else 0. They stay
       hidden until the user asks to see them, which show_unavailable says. counts says
       how many are shown when the list leaves some out, e.g., "14 of 20 shown, 6 unavailable
       hidden", else "".
     - checkbox lists: apply, what Apply would do (see Apply), or None if the ticks are the
       value or the field is not editable.
     - paths: path, folder and pattern (see FieldSpec).
     - matrices: rows and columns, their names, and cells, the text of each cell, by row. A
       cell has a name of its own (see cell_name).
     - hints: implied, the text of the value that the session reports as implied
       (View.implied), or ""; and suggested, the text of the value that the application
       suggests, or "" (see Presentation.suggestions). A field with an implied value has no
       suggestion.
    """

    name: str
    kind: str
    label: str
    hint: str = ""
    group: str | None = None
    others_label: str = ""
    text: str = ""
    editable: bool = False
    message: Message | None = None

    options: tuple = ()
    search: str = ""
    total: int = 0
    unavailable: int = 0
    show_unavailable: bool = False

    apply: Apply | None = None

    path: str | None = None
    folder: str | None = None
    pattern: str | None = None

    rows: tuple = ()
    columns: tuple = ()
    cells: tuple = ()

    implied: str = ""
    suggested: str = ""

    counts: str = field(init=False)

    def __post_init__(self):
        shown, hidden = len(self.options), self.unavailable and not self.show_unavailable
        counts = ""
        if shown < self.total or hidden:
            counts = f"{shown} of {self.total} shown"
            if hidden:
                counts += f", {self.unavailable} unavailable hidden"
        object.__setattr__(self, "counts", counts)


@dataclass(frozen=True)
class Button:
    """A button: the name of the intent it sends, its label, whether it is enabled, with a
    hint, e.g., why it is not, and its role: "danger" for a button that clears the user's
    choices, "safe" for one that keeps them, or "" for any other."""

    name: str
    label: str
    enabled: bool = True
    hint: str = ""
    role: str = ""


@dataclass(frozen=True)
class Prompt:
    """A question in a stage card: the text, the buttons that answer it, the stage the buttons
    act on, and its level: "danger" if an answer clears the user's choices, e.g., before a
    change in a finished stage clears the later ones, else "info"."""

    text: str
    buttons: tuple
    stage: str = ""
    level: str = "info"


@dataclass(frozen=True, kw_only=True)
class ToolPanel:
    """The panel of a tool in an open stage card.

    It consists of the title of the tool, its actions as Buttons, its own fields as Fields,
    its state ("idle", "running", "done", "failed" or "cancelled"), the lines of its output,
    the message of its last result, whether that result is a success (None before a run),
    the result's details, e.g., a traceback, (text, path) links, e.g., to a notebook, and
    whether the run can be cancelled. The question that confirms the stage is the card's
    prompt, not part of the panel.
    """

    title: str
    actions: tuple = ()
    fields: tuple = ()
    state: str = "idle"
    log: tuple = ()
    result: str = ""
    result_ok: bool | None = None
    details: str | None = None
    links: tuple = ()
    can_cancel: bool = False


@dataclass(frozen=True, kw_only=True)
class StageCard:
    """A stage as a card.

    It consists of the name of the stage, its title and description, the headings of the
    branches it is in (outer first), its state ("closed" or "active"), the summary of its
    values, the buttons, the fields, its tool panel or None, its message or None, a prompt or
    None, whether the last intent closed it (just_closed), the progress of an active stage
    with variables: (the number set, the number of variables, the number of those unset that
    are implied), or (), with its text, e.g., "2 of 7 set, 4 implied", and whether the card has
    the focus. An open card whose fields all have groups shows one group at a time: group is
    the one to show, and the card may have a diagram of the groups (see Diagram), or None.
    categories are the categories of options (see Presentation.categories) of an open card
    whose options or diagram have them, else (). The active stage's card has the presets it
    can start from (see Preset).

    The card with the focus is open, with its fields and tool panel; the others are folded,
    with a summary. The active card has the focus, unless the user returned to a finished
    stage; then that stage's card has it.
    """

    stage: str
    title: str
    description: str = ""
    headings: tuple = ()
    state: str = "active"
    summary: str = ""
    buttons: tuple = ()
    fields: tuple = ()
    tool: ToolPanel | None = None
    message: Message | None = None
    prompt: Prompt | None = None
    just_closed: bool = False
    progress: tuple = ()
    focus: bool = False
    group: str = ""
    diagram: Diagram | None = None
    categories: tuple = ()
    presets: tuple = ()

    progress_text: str = field(init=False)

    def __post_init__(self):
        text = ""
        if self.progress:
            done, total, implied = self.progress
            text = f"{done} of {total} set" + (f", {implied} implied" if implied else "")
        object.__setattr__(self, "progress_text", text)


@dataclass(frozen=True)
class OverviewEntry:
    """An entry of the overview: the stage, its title, its state ("closed", "active" or
    "upcoming"), the innermost heading of its branch, and the summary of a closed stage."""

    stage: str
    title: str
    state: str
    heading: str | None = None
    summary: str = ""


@dataclass(frozen=True)
class Phase:
    """A startup phase as the startup panel shows it: its name, its time in seconds once it
    ended, its state ("waiting", "running", "done" or "failed"), and the state's mark (see
    PHASE_MARKS)."""

    name: str
    seconds: float | None = None
    state: str = "waiting"

    mark: str = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "mark", PHASE_MARKS[self.state])


@dataclass(frozen=True)
class StartupPanel:
    """The startup panel: the phases, the name of the phase that failed, its message and the
    details (a traceback)."""

    phases: tuple = ()
    failed: str | None = None
    message: str = ""
    details: str | None = None


@dataclass(frozen=True)
class LogRecord:
    """A record of the log: the time, the level's name, the logger's name, the message and the
    details, e.g., a traceback."""

    time: str
    level: str
    logger: str
    message: str
    details: str | None = None


@dataclass(frozen=True)
class StatusLine:
    """The status line: the latest message, and the numbers of warnings and errors since the
    user last opened the log."""

    text: str = ""
    warnings: int = 0
    errors: int = 0


@dataclass(frozen=True, kw_only=True)
class Screen:
    """Everything a user can see at one moment (see the module's description).

    phase is "welcome" before the start, "starting" while the startup phases run, "failed"
    if one failed, and "ready" once the session has started. view is "main" or "help", the
    help with the log, whose records log has only then.
    open has the documents for the frontend to open now, if it can, e.g., a notebook that a
    tool wrote; a screen names a document once.
    """

    phase: str = "welcome"
    title: str = ""
    startup: StartupPanel = field(default_factory=StartupPanel)
    overview: tuple = ()
    cards: tuple = ()
    status_line: StatusLine = field(default_factory=StatusLine)
    log: tuple = ()
    log_level: str = "INFO"
    view: str = "main"
    help: str = ""
    open: tuple = ()
