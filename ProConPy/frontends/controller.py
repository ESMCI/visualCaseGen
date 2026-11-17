"""The controller of a frontend: it takes what the user does, as intents, calls the views of the
session, and returns what the user sees next, as a Screen (see screen).

The intents are:
 - start(): run the startup phases (see startup).
 - set(name, text): set a variable, or a field of the active stage's tool, from text.
 - pick(name, option): choose an option of a variable, by its text.
 - toggle(name, option) and apply(name): tick or untick an option of a checkbox list, and set
   the list to its ticked options.
 - search(name, text), page(name) and unavailable(name): filter a long list, show all of it or
   a page, and show or hide its options that are not valid.
 - explain(name, option): ask why an option is not valid.
 - button(stage, name): a button of a stage card or of its question: apply_defaults, revert,
   reopen, back, confirm, continue, change_confirmed, cancel or start_over.
 - preset(stage, name): start the active stage from a preset (see Presentation.presets): clear
   its choices and pick the preset's values in order.
 - show_group(stage, group): show the fields of a group in an open card whose fields all have
   groups (see StageCard.group).
 - run_tool(stage, action) and cancel_tool(stage): the buttons of a tool's panel.
 - show(view) and log_level(level): show the stages ("main") or the help with the log ("help"
   or "log"), and choose the least severe level the log shows.
Controller.handle(intent) returns the next Screen and the Outcome: accepted, refused (with the
text of describe), undecided, an error, or none for an intent that changes only the screen.

The controller keeps what belongs to the frontend and not to the session, for as long as it
applies. The messages of an intent, the stage whose question it refused and a change it holds
last until the next intent. The user's own choices, e.g., a search text, last until the user
changes them; the ticks of a checkbox list are dropped once its value changes or its card
folds. The group the user chose to show stays shown while its values stay as they were, or
while no group needs a value. The tools' runs last until their stage is reopened or the user
starts over. What the views and the presentation compute, e.g., validities and the reasons the
user asked for, is kept until the session changes, so a search or a page computes no validity.
The validities and reasons of a checkbox list's options follow its ticks (see _pending_ticks),
so they are kept by ticks too.

The controller is the one place that catches exceptions: one in an intent becomes the message
of the stage card, with the traceback in the log, and the next intent works as before. A tool
runs in a thread (see tools), and its news reaches on_change through the event loop given;
without a loop, e.g., in a test, wait_for_tool waits for the run.

One card is open, the one with the focus: the active stage's, unless the user returned to a
finished stage. Returning to a stage reopens it at once if no later stage has a choice or a
confirmation; else, or once all stages are closed, it only shows its card open. A change there,
e.g., a value or a run of its tool, is checked as if the stage were reopened, and then held
while the card asks whether to make it. When an intent closes stages whose values the earlier
choices implied, the card of such a stage stays open, naming the values, until the user clicks
Continue. So does the card of a stage that one intent closes by choosing several of its values,
e.g., a preset or Apply defaults, so that the user sees them before going on. A run that
confirms its stage leaves the card open with its result. Once all stages are closed, the last
card stays open and offers Start over.

An open card asks for the user's attention with one thing at a time (see _attention): a
question that holds a change; else the refusal of the last intent, while the stage's own
question waits; else that question. A stage's own questions are, in order: the notice of the
values just chosen or implied; Start over; Confirm, after its tool's work or for the
require-confirm policy; Continue, to go on with the values of the reopened stage; and Continue,
once the values of a stage with a text or number field are typed, since a typed value reaches
the session only when its box loses the focus.
"""

import collections
import dataclasses
import logging
import threading
import traceback
from dataclasses import dataclass

from ProConPy.kernel.session import INVALID, NOT_A_VALUE, UNDECIDED, Result
from ProConPy.kernel.spec import Choice, NumericVar, SomeOfVar, SpecError, Stage, When, stages
from ProConPy.kernel.views import describe

from .screen import (CHECKBOX_LIST, DROPDOWN, MATRIX, NUMBER, OPTION_TABLE, PAGE, TEXT,
                     Apply, Button, Field, Message, OptionRow, OverviewEntry, Presentation,
                     Prompt, Screen, StageCard, StatusLine, ToolPanel, cell_name, default_kind,
                     hides_unavailable, matches)
from .tools import RUNNING, ToolRun

logger = logging.getLogger(__name__)

#: The kinds of outcome of an intent.
ACCEPTED, REFUSED, NOT_DECIDED, ERROR, NONE = "accepted", "refused", "undecided", "error", \
    "none"

#: The label of the button that goes back to the finished stage before the active one, which
#: is above it.
BACK_LABEL = "▲ Back"


@dataclass(frozen=True)
class Intent:
    """What the user does: the kind of intent and its arguments (see the module's
    description). The class methods build each kind, e.g., Intent.set("x", "4")."""

    kind: str
    stage: str | None = None
    name: str | None = None
    text: str | None = None

    @classmethod
    def start(cls):
        return cls("start")

    @classmethod
    def set(cls, name, text):
        return cls("set", name=name, text=text)

    @classmethod
    def pick(cls, name, option):
        return cls("pick", name=name, text=option)

    @classmethod
    def toggle(cls, name, option):
        return cls("toggle", name=name, text=option)

    @classmethod
    def apply(cls, name):
        return cls("apply", name=name)

    @classmethod
    def search(cls, name, text=""):
        return cls("search", name=name, text=text)

    @classmethod
    def page(cls, name):
        return cls("page", name=name)

    @classmethod
    def unavailable(cls, name):
        return cls("unavailable", name=name)

    @classmethod
    def explain(cls, name, option):
        return cls("explain", name=name, text=option)

    @classmethod
    def button(cls, stage, name):
        return cls("button", stage=stage, name=name)

    @classmethod
    def preset(cls, stage, name):
        return cls("preset", stage=stage, name=name)

    @classmethod
    def show_group(cls, stage, group):
        return cls("show_group", stage=stage, name=group)

    @classmethod
    def run_tool(cls, stage, action):
        return cls("run_tool", stage=stage, name=action)

    @classmethod
    def cancel_tool(cls, stage):
        return cls("cancel_tool", stage=stage)

    @classmethod
    def show(cls, view):
        return cls("show", text=view)

    @classmethod
    def log_level(cls, level):
        return cls("log_level", text=level)


@dataclass(frozen=True)
class Outcome:
    """The outcome of an intent: its kind (ACCEPTED, REFUSED, NOT_DECIDED, ERROR or NONE) and
    a message."""

    kind: str
    message: str = ""

    def __bool__(self):
        return self.kind in (ACCEPTED, NONE)


class Controller:
    """The controller of one frontend of a session (see the module's description)."""

    def __init__(self, session=None, presentation=None, tools=None, config=None, startup=None,
                 log=None, title="", help_text="", loop=None):
        """Create a controller.

        Parameters
        ----------
        session : Session, optional
            The session. Without one, start() makes it with the startup.
        presentation : Presentation, optional
            How the application shows its variables and stages.
        tools : dict of str to Tool, optional
            The tool of each stage that has one.
        config : Mapping, optional
            The configuration that the tools read, before the values that the tools provide.
            By default, the session's configuration.
        startup : Startup, optional
            The phases that make the session. The last one may also put "tools", "config" and
            "presentation" in the results, e.g., tools that need the application's catalogs.
        log : Log, optional
            The log the frontend shows.
        title, help_text : str
            The title of the frontend and the text of its help.
        loop : asyncio event loop, optional
            The loop on which on_change is called when a tool has news.
        """
        self.presentation = presentation or Presentation()
        self.tools = dict(tools or {})
        self._config = config
        self.startup, self.log = startup, log
        self.title, self.help_text, self.loop = title, help_text, loop
        #: Called with the next Screen when it changes outside an intent, e.g., a tool's news.
        self.on_change = None
        self.session, self._phase, self._status = None, "welcome", ""
        # What the last intent leaves until the next one: the messages at fields and in
        # cards, the stage whose question it refused, the stages it closed, and the change it
        # holds until the user answers, as (intent, prompt), or None
        self._field_messages, self._stage_messages = {}, {}
        self._refused, self._just_closed, self._held = None, (), None
        # The frontend's own choices, which last across intents: the view, the search texts,
        # the lists shown in full, the lists that show their unavailable options, the ticks
        # of checkbox lists by name, as (ticked options, value, stage), and the texts of the
        # options ticked, in the order ticked, the group the user chose to show by stage, as
        # (group, its values then), the finished stage the user returned to, whose card is
        # open, or None, and the notice shown in that card, or None; _show_card sets both
        self._view = "main"
        self._search, self._all, self._unavailable, self._drafts = {}, set(), set(), {}
        self._ticks, self._groups = {}, {}
        self._viewing, self._notice = None, None
        # The tools' runs: the current or last run by stage, the stages whose finished run
        # was applied, the stages that a successful run confirmed, until they are reopened,
        # the documents the runs ask to open, until a screen names them, and whether a
        # refresh is pending, with the lock that guards it
        self._runs, self._applied, self._run_confirmed, self._opening = {}, set(), set(), []
        self._pending, self._lock = False, threading.Lock()
        # The kept displays: what the views and the presentation computed, by key, until the
        # session changes (see _kept)
        self._cache = {}
        if session is not None:
            self._attach(session)

    # The session

    def _attach(self, session):
        """Start showing a session."""
        self.session = session
        session.observe(self._session_changed)
        self._headings = _branch_headings(session.spec.pipeline, self.presentation)
        self._top_level = {n.name for n in session.spec.pipeline if isinstance(n, Stage)}
        self._phase = "ready"

    def _session_changed(self, session):
        """Forget the kept displays, since the session changed."""
        self._cache = {}

    @property
    def config(self):
        """Return the configuration that the tools read: the values that the tools provide
        (see Tool.provides), then the configuration given, or else the session's."""
        provided = {}
        for tool in self.tools.values():
            provided.update(tool.provides())
        base = self._config if self._config is not None else self.session.configuration
        return collections.ChainMap(provided, base)

    def close(self):
        """Cancel the tools' runs and stop observing the session."""
        for run in self._runs.values():
            if run.state == RUNNING:
                run.cancel()
        if self.session is not None:
            self.session.unobserve(self._session_changed)

    # Intents

    def handle(self, intent):
        """Do an intent and return the next Screen and the Outcome."""
        # The last intent's messages go first, so that a refusal that comes while a finished
        # run is applied stays
        self._field_messages, self._stage_messages = {}, {}
        self._refused, self._just_closed = None, ()
        asked, self._held = self._held, None
        self._apply_finished_runs()
        before = self._statuses()
        chosen = dict(self.session.choices) if self.session is not None else {}
        try:
            if intent.kind != "start" and self.session is None:
                outcome = Outcome(REFUSED, "The session has not started yet.")
            elif intent.kind == "button" and intent.name == "change_confirmed":
                # The answer to the question that holds a change
                if asked is not None and asked[1].stage == intent.stage:
                    outcome = self._make_change(intent.stage, asked[0])
                else:
                    outcome = Outcome(REFUSED, f"No change in {self._title(intent.stage)} "
                                               f"waits for an answer.")
            else:
                active = self.session.active if self.session is not None else None
                if intent.kind != "button" and active is not None and \
                        self._target(intent) == active:
                    # An intent on the active stage, e.g., from a script, opens its card
                    self._show_card(None)
                outcome = getattr(self, f"_do_{intent.kind}")(intent)
            self._after_intent()
            self._note_closed(before, chosen, intent, outcome)
            self._show_refusal(outcome)
        except Exception as error:
            outcome = self._error(error, intent)
        if outcome.message:
            self._status = outcome.message
        try:
            return self.screen(), outcome
        except Exception as error:
            # Without a screen, the help shows the log, with the error and its traceback
            outcome = self._error(error, intent)
            self._view = "help"
            if self.log is not None:
                self.log.mark_read()
            return Screen(phase=self._phase, title=self.title,
                          status_line=StatusLine(outcome.message, *self._counts()),
                          view="help", help=self.help_text,
                          log=self.log.records if self.log is not None else (),
                          log_level=self.log.level if self.log is not None else "INFO"), outcome

    def _target(self, intent):
        """Return the stage an intent concerns: its stage, else its variable's stage, or
        None."""
        if intent.stage is not None:
            return intent.stage
        view = self.session.views.get(intent.name) if intent.name is not None else None
        return view.stage if view is not None else None

    def _show_refusal(self, outcome):
        """Show a refusal that no field or card shows, e.g., of a click on a button of a stage
        that is no longer active, in the card that has the focus, since a frontend need not
        show the status line."""
        if outcome.kind not in (REFUSED, NOT_DECIDED) or not outcome.message:
            return
        if self._refused is not None or self.session is None:
            # A refused question turns red, and it says why
            return
        shown = [m.text for m in (*self._field_messages.values(),
                                  *self._stage_messages.values())]
        if outcome.message in shown:
            return
        stage = self._viewing or self.session.active
        if stage is not None and stage not in self._stage_messages:
            self._stage_messages[stage] = Message("warning", outcome.message)

    def _statuses(self):
        """Return the status of each stage, or {} before the session starts."""
        if self.session is None:
            return {}
        return {stage: self.session.status(stage) for stage in self.session.stage_views}

    def _note_closed(self, before, chosen, intent, outcome):
        """Note the stages that the intent closed, given the statuses and the choices before
        it. If the intent closed its stage by choosing several of its values at once, e.g., a
        preset, or the earlier choices implied some values of the stages just closed, show the
        card of the intent's stage, or of the first such stage, with a notice that continues.
        The notice starts with the outcome's message, e.g., the preset the stage started from,
        and names the implied values."""
        after = self._statuses()
        self._just_closed = tuple(s for s, status in after.items()
                                  if status == "closed" and before.get(s) not in (None, "closed"))
        parts, implying = [], []
        for stage in self._just_closed:
            implied = [self._label(name) + " = " + self.session.views[name].codec.render(
                           self.session.configuration.get(name))
                       for name in self.session.stage_views[stage].variables
                       if name not in self.session.choices]
            if implied:
                parts.append(f"{self._title(stage)}: {', '.join(implied)}")
                implying.append(stage)
        several, stage = False, self._target(intent) if self._just_closed else None
        if stage in self._just_closed:
            choices = self.session.choices
            several = sum(1 for name in self.session.stage_views[stage].variables
                          if name in choices and (name not in chosen
                                                  or chosen[name] != choices[name])) > 1
        if not parts and not several:
            return
        if stage not in implying and not several:
            stage = implying[0]
        texts = [outcome.message] if several and outcome.message else []
        if parts:
            texts.append(f"Your choices imply the remaining values of {' and of '.join(parts)}.")
        if several:
            texts.append("Check the values, then continue.")
        self._show_card(stage, _prompt(stage, " ".join(texts), "continue", "Continue",
                                  "Go on to the next step."))

    def _show_card(self, stage, notice=None):
        """Show the card of a finished stage, or of the active stage if stage is None, with a
        notice in it or None. Showing another card drops the notice, since it is about that
        card."""
        self._viewing, self._notice = stage, notice

    def _label(self, name):
        """Return the label of a variable as its field shows it."""
        spec = self.presentation.field(self.session, name)
        variable = self.session.views[name].variable
        label = spec.label or variable.label or name
        if spec.group and not label.startswith(spec.group):
            return f"{spec.group} {label}"
        return label

    def _error(self, error, intent):
        """Show an exception in the stage card and log its traceback."""
        details = traceback.format_exc()
        text = _error_text(error)
        logger.error(text, exc_info=error)
        if self.session is not None:
            stage = self._target(intent) or self.session.active
            if stage is not None:
                self._stage_messages[stage] = Message("error", text, details)
        return Outcome(ERROR, text)

    def _do_start(self, intent):
        if self.session is not None:
            return Outcome(NONE, "The session has started already.")
        if self.startup is None:
            return Outcome(REFUSED, "There is nothing to start.")
        self._phase = "starting"
        session = self.startup.run(progress=self._progress)
        if session is None:
            self._phase = "failed"
            text = f"The startup failed in the phase {self.startup.failed!r}: " \
                   f"{self.startup.message}"
            logger.error(text + "\n" + (self.startup.details or ""))
            return Outcome(ERROR, text)
        results = self.startup.results
        self.tools.update(results.get("tools", {}))
        self._config = results.get("config", self._config)
        self.presentation = results.get("presentation", self.presentation)
        self._attach(session)
        return Outcome(ACCEPTED, "Ready.")

    def _progress(self):
        """Show the startup panel as the phases run."""
        if self.on_change is not None:
            self.on_change(self.screen())

    def _do_set(self, intent):
        name, text = intent.name, intent.text
        # A field of the active stage's tool is the tool's, even if the spec declares a
        # variable of that name, e.g., for the tool to check its values
        tool = self.tools.get(self.session.active)
        settable = _settable(tool.fields(self.config)) if tool is not None else {}
        if name in settable:
            run = self._runs.get(self.session.active)
            if run is not None and run.state == RUNNING:
                return Outcome(REFUSED, f"Wait until {tool.title} finishes.")
            problem = tool.set_field(name, text)
            if problem is not None:
                # At the field, e.g., the matrix whose cell the text was for
                self._field_messages[settable[name]] = Message("error", problem)
                return Outcome(REFUSED, problem)
            return Outcome(ACCEPTED)
        if name not in self.session.views:
            return Outcome(REFUSED, f"There is no field {name!r} to set.")
        view = self.session.views[name]
        try:
            value = None if text is None else view.codec.parse(text)
        except ValueError as error:
            return self._result(Result(False, NOT_A_VALUE, str(error)), name)
        return self._change(intent, name, value)

    def _do_pick(self, intent):
        name = intent.name
        view = self.session.views[name]
        option = next((o for o in view.options if str(o) == intent.text), None)
        if option is None:
            message = f"{name} has no option {intent.text!r}."
            self._field_messages[name] = Message("error", message)
            return Outcome(REFUSED, message)
        # Picking an option of a set chooses that option alone
        value = frozenset({option}) if isinstance(view.variable, SomeOfVar) else option
        return self._change(intent, name, value)

    def _do_toggle(self, intent):
        name = intent.name
        view = self.session.views[name]
        option = next((o for o in view.options if str(o) == intent.text), None)
        if option is None:
            return Outcome(REFUSED, f"{name} has no option {intent.text!r}.")
        draft = self._draft(name)
        draft = draft - {option} if option in draft else draft | {option}
        self._drafts[name] = (draft, view.value, view.stage)
        order = [t for t in self._ticks.get(name, ()) if t != intent.text]
        self._ticks[name] = order + [intent.text] if option in draft else order
        return Outcome(NONE)

    def _do_apply(self, intent):
        return self._change(intent, intent.name, self._draft(intent.name))

    def _do_search(self, intent):
        self._search[intent.name] = intent.text or ""
        return Outcome(NONE)

    def _do_page(self, intent):
        self._all ^= {intent.name}
        return Outcome(NONE)

    def _do_unavailable(self, intent):
        self._unavailable ^= {intent.name}
        return Outcome(NONE)

    def _do_explain(self, intent):
        name, text = intent.name, intent.text
        view = self.session.views[name]
        option = next((o for o in view.options if str(o) == text), None)
        if option is None:
            return Outcome(REFUSED, f"{name} has no option {text!r}.")
        ticks = self._pending_ticks(name)
        valid = dict((o.value, o.valid) for o in self._display(name, ticks).options).get(option)
        if valid is True:
            reason = f"{name} can be {text}."
        else:
            explanation = view.explain(option, ticks)
            if explanation is None:
                reason = (f"{name} cannot be {text}." if valid is False else
                          f"The solver did not decide whether {name} can be {text}.")
            else:
                reason = describe(self.session, Result(False, INVALID,
                                                       f"{name} cannot be {text}.",
                                                       explanation),
                                  {name: ticks} if ticks is not None else None)
        # The option shows its reason until the session or the ticks change
        self._cache[("reason", name, text, ticks)] = reason
        return Outcome(NONE, reason)

    def _do_button(self, intent):
        stage, name = intent.stage, intent.name
        view = self.session.stage_views[stage]
        if name == "cancel":
            return Outcome(NONE)
        if name == "continue":
            return self._continue(stage)
        if name == "start_over":
            return self._start_over()
        if name in ("reopen", "back"):
            return self._return_to(stage if name == "reopen" else self._previous(stage))
        if name == "revert" and stage == self._viewing:
            return self._ask(stage, intent, f"Clear the choices of {self._title(stage)}",
                             "Clear")
        if name == "confirm":
            return self._confirm(stage)
        if name in ("apply_defaults", "revert"):
            return self._result(getattr(view, name)(), stage=stage)
        return Outcome(REFUSED, f"Stage {stage!r} has no button {name!r}.")

    def _do_preset(self, intent):
        """Start the active stage from a preset: clear its choices, then pick the preset's
        values in order, up to the first that is refused."""
        stage = intent.stage
        if stage != self.session.active or self._viewing is not None:
            return Outcome(REFUSED, f"{self._title(stage)} is not the current step.")
        preset = next((p for p in self.presentation.presets(self.session, stage)
                       if p.name == intent.name), None)
        if preset is None:
            return Outcome(REFUSED, f"{self._title(stage)} has no preset {intent.name!r}.")
        if any(n in self.session.choices for n in self.session.stage_views[stage].variables):
            outcome = self._result(self.session.stage_views[stage].revert(), stage=stage)
            if outcome.kind != ACCEPTED:
                return outcome
        for name, text in preset.values:
            outcome = self._do_pick(Intent.pick(name, text))
            if outcome.kind not in (ACCEPTED, NONE):
                return outcome
        return Outcome(ACCEPTED, f"Started from {preset.label}.")

    def _do_show_group(self, intent):
        """Show the fields of a group in an open card, until its values change while another
        group needs a value (see _shown_group)."""
        stage, group = intent.stage, intent.name
        if stage not in (self.session.active, self._viewing):
            return Outcome(REFUSED, f"{self._title(stage)} is not open.")
        values = self._group_values(stage, group)
        if not values:
            return Outcome(REFUSED, f"{self._title(stage)} has no group {group!r}.")
        self._groups[stage] = (group, values)
        return Outcome(NONE)

    def _group_values(self, stage, group):
        """Return the values of the variables of a stage's group, in order."""
        names = self.session.stage_views[stage].variables
        return tuple(self.session.views[n].value for n in names
                     if self.presentation.field(self.session, n).group == group)

    def _shown_group(self, stage, fields):
        """Return the group whose fields an open card shows, if its fields all have groups.

        It is the group the user chose last, while its values stay as they were then, or
        while no group needs a value. Else it is the first group that needs a value, so the
        user is led from one group to the next: a group needs a value if its fields have
        none; one without an implied value comes first, and once none is left, one with an
        implied value, which the user still sets. Without a group that needs a value, it is
        the first group."""
        needed = [f.group for f in fields if not f.text and not f.implied] or \
            [f.group for f in fields if not f.text]
        chosen = self._groups.get(stage)
        if chosen is not None and (not needed or self._group_values(stage, chosen[0]) ==
                                   chosen[1]):
            return chosen[0]
        return needed[0] if needed else fields[0].group

    def _do_run_tool(self, intent):
        stage, action = intent.stage, intent.name
        tool = self.tools.get(stage)
        if tool is None:
            return Outcome(REFUSED, f"Stage {stage!r} has no tool.")
        if stage == self._viewing:
            label = dict(tool.actions).get(action, action)
            return self._ask(stage, intent, label, label)
        if self.session.status(stage) != "active":
            return Outcome(REFUSED, f"Stage {stage!r} is not the active stage.")
        run = self._runs.get(stage)
        if run is not None and run.state == RUNNING:
            return Outcome(REFUSED, f"{tool.title} is running.")
        config = self.config
        missing = tool.missing(action, config)
        if missing:
            return Outcome(REFUSED, f"Set {self._labels(missing)} before running {tool.title}.")
        if not tool.available(action, config):
            return Outcome(REFUSED, f"{dict(tool.actions)[action]} is not available.")
        self._runs[stage] = ToolRun(tool, action, config, self._notify)
        self._applied.discard(stage)
        return Outcome(ACCEPTED, f"{tool.title} started.")

    def _do_cancel_tool(self, intent):
        run = self._runs.get(intent.stage)
        if run is None or run.state != RUNNING:
            return Outcome(REFUSED, "No tool is running.")
        run.cancel()
        return Outcome(ACCEPTED, f"{run.tool.title} is being cancelled.")

    def _do_show(self, intent):
        self._view = "help" if intent.text == "log" else intent.text
        if self._view == "help" and self.log is not None:
            self.log.mark_read()
        return Outcome(NONE)

    def _do_log_level(self, intent):
        if self.log is not None:
            self.log.level = intent.text
        return Outcome(NONE)

    def _confirm(self, stage):
        """Confirm a stage, after its tool, if it has one, allows it."""
        tool = self.tools.get(stage)
        if tool is not None and self.session.status(stage) == "active":
            ready, why = tool.confirmable(self.config)
            if not ready:
                # The question, in a red frame, says why
                self._refused = stage
                return Outcome(REFUSED, why)
        outcome = self._result(self.session.stage_views[stage].confirm(), stage=stage)
        if not outcome:
            # The question turns red; the card's message says why
            self._refused = stage
        return outcome

    def _labels(self, names):
        """Return the labels of variables, or the names of a tool's own fields, as a list in
        text, e.g., "Number of cores, Name of the run"."""
        return ", ".join(self._label(n) if self.session is not None and n in self.session.views
                         else n for n in names)

    def _result(self, result, name=None, stage=None):
        """Return the outcome of a transition's result, and show a refusal, or the message of
        an accepted transition, e.g., that some defaults were not applied, at its field or in
        its stage card."""
        if result:
            if result.message:
                if name is not None:
                    self._field_messages[name] = Message("info", result.message)
                elif stage is not None:
                    self._stage_messages[stage] = Message("info", result.message)
            return Outcome(ACCEPTED, result.message)
        text = describe(self.session, result)
        if name is not None:
            self._field_messages[name] = Message("error", text)
        else:
            self._stage_messages[stage] = Message("error", text)
        return Outcome(NOT_DECIDED if result.reason == UNDECIDED else REFUSED, text)

    def _change(self, intent, name, value):
        """Set a variable to a value, the change that an intent asks for. A variable of the
        finished stage the user returned to is not set at once: the value is checked as if the
        stage were reopened, and the card asks whether to make the change."""
        view = self.session.views[name]
        if view.stage is None or view.stage != self._viewing:
            return self._result(view.apply(value), name)
        if value == view.value:
            return Outcome(NONE)
        result = view.check(value, reopened=True)
        if not result:
            return self._result(result, name)
        shown = view.codec.render(value) if value is not None else "no value"
        return self._ask(view.stage, intent, f"Change {self._label(name)} to {shown}", "Change",
                         name)

    def _ask(self, stage, intent, change, verb, name=None):
        """Hold a change in the stage the user returned to, and ask in its card whether to
        make it, since reopening the stage clears the later choices. The field of the variable
        that the change sets, if any, says that the change waits."""
        lost = self._lost_by_reopening(stage)
        if not lost:
            return self._make_change(stage, intent)
        prompt = Prompt(
            f"{change}? This clears your choices in {len(lost)} later "
            f"stage{'s' if len(lost) > 1 else ''}: {', '.join(lost)}.",
            (Button("change_confirmed", verb, role="danger"),
             Button("cancel", "Cancel", role="safe")), stage, "danger")
        self._held = (intent, prompt)
        if name is not None:
            # The field shows the value until the answer, and again after Cancel
            self._field_messages[name] = Message("info", "This change waits for your answer "
                                                         "below.")
        return Outcome(NONE, prompt.text)

    def _make_change(self, stage, intent):
        """Reopen the stage the user returned to and do the held intent in it."""
        self._show_card(None)
        result = self.session.stage_views[stage].reopen()
        if not result:
            return self._result(result, stage=stage)
        return getattr(self, f"_do_{intent.kind}")(intent)

    def _return_to(self, stage):
        """Return to a stage, e.g., by the button of its folded card. The active stage's card
        opens. A finished stage is reopened at once if that clears no later choice; else, or
        once all stages are closed, its card only opens, and a change in it asks first."""
        if stage is None:
            return Outcome(REFUSED, "There is no finished stage to go back to.")
        if stage == self.session.active:
            self._show_card(None)
            return Outcome(NONE)
        if self.session.status(stage) != "closed":
            return Outcome(REFUSED, f"{self._title(stage)} is not a finished stage.")
        if self.session.active is None or self._lost_by_reopening(stage):
            self._show_card(stage)
            return Outcome(NONE)
        self._show_card(None)
        return self._result(self.session.stage_views[stage].reopen(), stage=stage)

    def _previous(self, stage):
        """Return the finished stage just before a stage, or None."""
        names = list(self.session.stage_views)
        before = [n for n in names[:names.index(stage)] if self.session.status(n) == "closed"]
        return before[-1] if before else None

    def _lost_by_reopening(self, stage):
        """Return the titles of the stages after a stage that have a value the user chose or
        a confirmation.

        These are the stages whose choices and confirmations Session.reopen clears, by the
        same rule: every stage after the reopened one. A change of that rule in the session
        must be made here too.
        """
        session = self.session
        names = list(session.stage_views)
        later = names[names.index(stage) + 1:]
        lost = []
        for name in later:
            chosen = any(v in session.choices for v in session.stage_views[name].variables)
            if chosen or name in session.confirmed:
                lost.append(self._title(name) + (" (confirmed)" if name in session.confirmed
                                                 else ""))
        return lost

    def _after_intent(self):
        """Stop showing a finished stage that is no longer closed, and drop the drafts and
        runs that no longer apply."""
        if self.session is None:
            return
        if self._viewing is not None and self.session.status(self._viewing) != "closed":
            self._show_card(None)
        active = self.session.active
        if active is None and self._viewing is None:
            # All stages are closed: the last one's card stays open, to start over
            self._show_card(self._last_stage())
        for name, (draft, value, stage) in list(self._drafts.items()):
            if stage not in (active, self._viewing) or self.session.views[name].value != value:
                del self._drafts[name]
        self._ticks = {n: t for n, t in self._ticks.items() if n in self._drafts}
        self._groups = {s: g for s, g in self._groups.items() if s in (active, self._viewing)}
        for stage, run in list(self._runs.items()):
            if run.state == RUNNING and stage != active:
                run.cancel()
                del self._runs[stage]
        for stage in list(self._run_confirmed):
            if self.session.status(stage) != "closed":
                # The change undoes the run's work: e.g., what a run that completes the last
                # stage's work made belongs to another configuration now, so the run's output
                # and result are no longer shown
                self._run_confirmed.discard(stage)
                self._runs.pop(stage, None)
                self._applied.discard(stage)
                self.tools[stage].reset()

    def _last_stage(self):
        """Return the last closed stage once all stages are closed, or None."""
        if self.session.active is not None:
            return None
        closed = [s for s in self.session.stage_views if self.session.status(s) == "closed"]
        return closed[-1] if closed else None

    # Tools

    def _notify(self):
        """Ask the event loop to show a tool's news. Called from the tool's thread."""
        if self.loop is None:
            return
        with self._lock:
            if self._pending:
                return
            self._pending = True
        self.loop.call_soon_threadsafe(self._refresh)

    def _refresh(self):
        """Show a tool's news, on the event loop."""
        with self._lock:
            self._pending = False
        try:
            self._apply_finished_runs()
            if self.on_change is not None:
                self.on_change(self.screen())
        except Exception as error:
            logger.error(_error_text(error), exc_info=error)

    def _apply_finished_runs(self):
        """Give each tool the result of its finished run, once, note a document it asks to
        open, and confirm the stage of a tool whose successful run confirms it. That stage's
        card then stays open with the result."""
        for stage, run in list(self._runs.items()):
            if run.state == RUNNING or stage in self._applied:
                continue
            self._applied.add(stage)
            tool = run.tool
            # The tool's fields as the run left them, which no set changed while it ran
            tool.result, tool.ran_with = run.result, tool.snapshot(run.config)
            level = "INFO" if run.result.ok else "WARNING"
            if self.log is not None:
                self.log.add(level, f"{tool.title}: {run.result.message}", "",
                             run.result.details)
            self._status = f"{tool.title}: {run.result.message}"
            if run.result.open:
                self._opening.append(str(run.result.open))
            if run.result.ok and run.action in tool.confirms and self.session.active == stage:
                result = self.session.stage_views[stage].confirm()
                if not result:
                    self._stage_messages[stage] = Message("error",
                                                          describe(self.session, result))
                else:
                    # The card stays open, so the user sees the result of the run
                    self._show_card(stage)
                    self._run_confirmed.add(stage)

    def wait_for_tool(self, stage, timeout=None):
        """Wait for the run of a stage's tool, apply its result and return the next Screen."""
        run = self._runs.get(stage)
        if run is not None:
            run.wait(timeout)
        self._apply_finished_runs()
        return self.screen()

    def run_of(self, stage):
        """Return the current or last run of a stage's tool, or None."""
        return self._runs.get(stage)

    # The screen

    def screen(self):
        """Return what the user sees now."""
        status = StatusLine(self._status, *self._counts())
        log = self.log.records if self.log is not None and self._view == "help" else ()
        level = self.log.level if self.log is not None else "INFO"
        startup = self.startup.panel() if self.startup is not None else None
        common = dict(title=self.title, status_line=status, log=log, log_level=level,
                      view=self._view, help=self.help_text)
        if startup is not None:
            common["startup"] = startup
        if self.session is None:
            return Screen(phase=self._phase, **common)
        overview, cards = self._stages()
        opening, self._opening = tuple(self._opening), []
        return Screen(phase="ready", overview=overview, cards=cards, open=opening, **common)

    def _counts(self):
        """Return the numbers of warnings and errors since the log was opened."""
        if self.log is None:
            return 0, 0
        return self.log.warnings, self.log.errors

    def _title(self, stage):
        """Return the title of a stage."""
        return self.presentation.stage_text(self.session, stage)[0]

    def _stages(self):
        """Return the overview and the stage cards: the card with the focus is open, and the
        others are folded."""
        session = self.session
        overview, cards = [], []
        for stage in session.stage_views:
            status = session.status(stage)
            headings = self._headings.get(stage, ())
            heading = headings[-1] if headings else None
            if status == "closed":
                summary = self._summary(stage)
                overview.append(OverviewEntry(stage, self._title(stage), "closed", heading,
                                              summary))
                if stage == self._viewing:
                    cards.append(self._open_card(stage, headings, summary))
                    continue
                cards.append(StageCard(
                    stage=stage, title=self._title(stage), headings=headings, state="closed",
                    just_closed=stage in self._just_closed, summary=summary,
                    buttons=(Button("reopen", "Return here", True,
                                    "Click to show this stage and change its values."),),
                    message=self._stage_messages.get(stage)))
            elif status == "active":
                overview.append(OverviewEntry(stage, self._title(stage), "active", heading))
                if self._viewing is None:
                    cards.append(self._open_card(stage, headings))
                    continue
                cards.append(StageCard(
                    stage=stage, title=self._title(stage), headings=headings, state="active",
                    summary=self._progress_text(stage),
                    buttons=(Button("reopen", "Return here", True,
                                    "Click to go back to the current step."),),
                    message=self._stage_messages.get(stage)))
            elif status == "not reached" and stage in self._top_level:
                overview.append(OverviewEntry(stage, self._title(stage), "upcoming"))
        return tuple(overview), tuple(cards)

    def _progress_text(self, stage):
        """Return the values set in the active stage, for its folded card."""
        session = self.session
        names = session.stage_views[stage].variables
        values = [session.views[n].codec.render(session.configuration[n]) for n in names
                  if n in session.configuration]
        if not names:
            return ""
        if not values:
            return f"0 of {len(names)} set"
        if len(values) < len(names):
            return f"{', '.join(values)} ({len(values)} of {len(names)} set)"
        return ", ".join(values)

    def _summary(self, stage):
        """Return the summary of a closed stage."""
        session = self.session
        custom = self.presentation.summary(session, stage)
        if custom is not None:
            return custom
        parts = []
        for name in session.stage_views[stage].variables:
            view = session.views[name]
            text = view.codec.render(view.value)
            if name not in session.choices:
                text += " (implied)"
            parts.append(text)
        return ", ".join(parts) if parts else "confirmed"

    def _open_card(self, stage, headings, summary=""):
        """Return the open card of a stage: the active one, or the finished one the user
        returned to, which has Clear as its only button and no progress."""
        session = self.session
        view = session.stage_views[stage]
        title, description = self.presentation.stage_text(session, stage)
        tool = self.tools.get(stage)
        fields = tuple(self._field(name) for name in view.variables)
        panel = self._tool_panel(stage, tool) if tool else None
        message, prompt = self._attention(stage, fields, tool, panel)
        diagram = self._kept(("diagram", stage),
                             lambda: self.presentation.diagram(session, stage))
        group = (self._shown_group(stage, fields) if fields and all(f.group for f in fields)
                 else "")
        categories = ()
        if diagram is not None or any(r.category for f in fields for r in f.options):
            categories = self._kept(("categories",),
                                    lambda: tuple(self.presentation.categories()))
        if diagram is not None:
            _check_diagram(stage, diagram, categories, fields)
        card = dict(stage=stage, title=title, description=description, headings=headings,
                    fields=fields, tool=panel, message=message, prompt=prompt, focus=True,
                    group=group, diagram=diagram, categories=categories)
        if stage == self._viewing:
            buttons = ()
            if any(n in session.choices for n in view.variables):
                buttons = (Button("revert", "Clear", True,
                                  "Clear the choices of this stage and the later ones."),)
            return StageCard(state="closed", summary=summary, buttons=buttons,
                             just_closed=stage in self._just_closed, **card)
        buttons = []
        previous = self._previous(stage)
        if previous is not None:
            buttons.append(Button("back", BACK_LABEL, True, f"Go back to {self._title(previous)}."))
        if "apply_defaults" in view.buttons:
            buttons.append(Button("apply_defaults", "Defaults"))
        if "revert" in view.buttons:
            buttons.append(Button("revert", "Clear", True, "Clear the choices of this stage."))
        presets = self._kept(("presets", stage),
                             lambda: tuple(self.presentation.presets(session, stage)))
        progress = ()
        if fields:
            done = sum(1 for f in fields if f.text or f.name in session.configuration)
            implied = sum(1 for f in fields if not f.text and f.implied)
            progress = (done, len(fields), implied)
        return StageCard(state="active", buttons=tuple(buttons), progress=progress,
                         presets=presets, **card)

    def _attention(self, stage, fields, tool, panel):
        """Return the message and the prompt of an open card, so that one thing at a time asks
        for the user's attention, by urgency: a question that holds the user's change; else
        the refusal of the last intent, at a field, at a field of the tool's panel, or in the
        card, while the stage's own question (see _own_question) waits; else that question.
        A refused question is red, and it carries the card's error or warning, so the refusal
        is not a second message."""
        message = self._stage_messages.get(stage)
        if self._held is not None and self._held[1].stage == stage:
            return message, self._held[1]
        refusal = message is not None and message.level in ("error", "warning")
        prompt = self._own_question(stage, fields, tool)
        if prompt is not None and stage == self._refused:
            if refusal:
                return None, dataclasses.replace(prompt, text=message.text, level="danger")
            return message, dataclasses.replace(prompt, level="danger")
        shown = fields + (panel.fields if panel is not None else ())
        if refusal or any(f.message is not None and f.message.level in ("error", "warning")
                          for f in shown):
            return message, None
        return message, prompt

    def _own_question(self, stage, fields, tool):
        """Return the question of a stage's open card, or None. It is, in order: the notice of
        the implied values of this stage; Start over, on the last stage once all stages are
        closed; and for the active stage, one of these:
         - Confirm, if the stage waits for its tool's work, with what is left, if anything.
           Confirm stays enabled, since the work may end outside the GUI, e.g., a notebook
           that writes files, so a click checks again. A tool that confirms the stage by a
           run asks for no Confirm.
         - Confirm, for the require-confirm policy.
         - Continue, for the reopened stage, to go on with its values.
         - Continue, for a stage with a text or number field. A typed value reaches the
           session when its box loses the focus, so the user needs something to click.
        """
        session = self.session
        if stage == self._viewing and self._notice is not None:
            return self._notice
        if stage == self._last_stage():
            return _prompt(stage, self.presentation.complete_text(session), "start_over",
                           "Start over", "Clear all choices and begin again.", "danger")
        if stage != session.active:
            return None
        view = session.stage_views[stage]
        if "confirm" in view.buttons:
            if tool is not None:
                if not any(action in tool.confirms for action, _ in tool.actions):
                    ready, why = tool.confirmable(self.config)
                    return _prompt(stage, "Confirm to go on." if ready else f"{why} Then confirm.",
                                   "confirm", "Confirm", "Check and go on.")
            elif "require-confirm" in view.policy:
                return _prompt(stage, "Confirm to go on.", "confirm", "Confirm")
            else:
                # Continue stays enabled: a value typed last reaches the session when its
                # text box loses the focus, i.e., just before the click
                missing = [n for n in view.variables if n not in session.configuration]
                return _prompt(stage, "Set all values to go on." if missing else
                               "Keep these values and go on?", "confirm", "Continue",
                               "Keep these values and go on.")
        if any(f.editable and f.kind in (TEXT, NUMBER) for f in fields):
            return _prompt(stage, "Fill in the values above, then continue.", "continue",
                           "Continue", "Go on once the values are set.")
        return None

    def _continue(self, stage):
        """Go on from a stage: from the finished stage the user sees, to the active one; from
        the active stage, once its values are set. The typed value of a text box arrives just
        before the click, and may close the stage, so a stage that is no longer active goes
        on without a word."""
        if stage == self._viewing:
            self._show_card(None)
            return Outcome(NONE)
        if self.session.status(stage) != "active":
            return Outcome(NONE)
        missing = [n for n in self.session.stage_views[stage].variables
                   if n not in self.session.configuration]
        if not missing:
            return Outcome(NONE)
        self._refused = stage
        message = f"Set {self._labels(missing)} to go on."
        self._stage_messages[stage] = Message("warning", message)
        return Outcome(REFUSED, message)

    def _start_over(self):
        """Clear all choices and the tools' runs, to begin a new configuration."""
        first = next(iter(self.session.stage_views))
        result = self.session.revert(first)
        if result:
            self._runs, self._applied, self._run_confirmed = {}, set(), set()
            for tool in self.tools.values():
                tool.reset()
        return self._result(result, stage=first)

    def _kept(self, key, compute):
        """Return a value kept until the session changes: compute() on the first call, and
        the same value after."""
        if key not in self._cache:
            self._cache[key] = compute()
        return self._cache[key]

    def _display(self, name, ticks=None):
        """Return the display of a variable, kept until the session changes, with the
        validities of the ticks of a checkbox list if given (see _pending_ticks)."""
        return self._kept(("display", name, ticks),
                          lambda: self.session.views[name].display(ticks))

    def _pending_ticks(self, name):
        """Return the ticks of a checkbox list if they differ from its value, else None. The
        session does not have them, so the marks of the options and their reasons are worked
        out with them (see VariableView.display and explain)."""
        view = self.session.views[name]
        kind = self.presentation.field(self.session, name).kind or default_kind(view.variable)
        if kind != CHECKBOX_LIST or name not in self._drafts:
            return None
        draft = self._drafts[name][0]
        return None if draft == frozenset(view.value or ()) else draft

    def _draft(self, name):
        """Return the draft of a checkbox list: the ticked options, or the value."""
        if name in self._drafts:
            return self._drafts[name][0]
        return frozenset(self.session.views[name].value or ())

    def _field(self, name):
        """Return the field of a variable of the active stage, or of the finished stage the
        user returned to, whose changes are checked as if it were reopened."""
        session = self.session
        view = session.views[name]
        ticks = self._pending_ticks(name)
        display = self._display(name, ticks)
        viewed = view.stage is not None and view.stage == self._viewing
        editable = display.editable or viewed
        spec = self.presentation.field(session, name)
        variable = view.variable
        kind = spec.kind or default_kind(variable)
        descriptions = self._kept(("descriptions", name),
                                  lambda: self.presentation.descriptions(session, name))
        is_set = isinstance(variable, SomeOfVar)
        draft = self._draft(name) if kind == CHECKBOX_LIST else None
        hidden = self._kept(("hidden", name), lambda: self.presentation.hidden(session, name))
        categories = self._kept(("option categories", name),
                                lambda: self.presentation.option_categories(session, name))
        rows = []
        for option in display.options:
            value = option.value
            selected = value in (display.value or ()) if is_set else value == display.value
            ticked = draft is not None and value in draft
            if value in hidden and not selected and not ticked:
                continue
            rows.append(OptionRow(text=option.text, description=descriptions.get(value, ""),
                                  valid=option.valid, selected=selected, ticked=ticked,
                                  reason=self._cache.get(("reason", name, option.text,
                                                          ticks)),
                                  category=categories.get(value, "")))
        listed = len(rows)
        search = self._search.get(name, "")
        if search and kind in (OPTION_TABLE, CHECKBOX_LIST, DROPDOWN):
            rows = [r for r in rows if matches(f"{r.text} {r.description}", search)]
        # The options that are not valid, of a long list, are hidden until asked for
        # A short list shows its options that are not valid, muted, so it counts none
        hides = hides_unavailable(kind, listed)
        unavailable = sum(1 for r in rows if r.valid is False and not (r.selected or r.ticked)) \
            if hides else 0
        show_unavailable = name in self._unavailable
        if hides and not show_unavailable:
            rows = [r for r in rows if r.valid is not False or r.selected or r.ticked]
        total = len(rows)
        if kind in (OPTION_TABLE, CHECKBOX_LIST) and name not in self._all:
            rows = rows[:PAGE]
        implied = ""
        if display.value is None and editable:
            valid = [o for o in display.options if o.valid is True]
            # The session says whether a value is implied; one valid option is only a sign
            # of it, e.g., the empty set may be valid too
            if len(valid) == 1 or isinstance(variable, NumericVar):
                value = self._kept(("implied", name), lambda: view.implied)
                if value is not None and isinstance(variable, NumericVar):
                    # In the form of the variable's values, e.g., 360.0
                    value = float(value) if variable.type == "real" else int(value)
                implied = view.codec.render(value)
        suggested = ""
        if display.value is None and editable and not implied and view.stage is not None:
            suggestions = self._kept(("suggestions", view.stage),
                                     lambda: self.presentation.suggestions(session, view.stage))
            suggested = suggestions.get(name) or ""
        apply = None
        if draft is not None and editable:
            chosen = frozenset(display.value or ())
            if draft != chosen:
                result = self._kept(("check", name, draft),
                                    lambda: view.check(draft, reopened=viewed))
                texts = {str(o) for o in draft}
                last = next((t for t in reversed(self._ticks.get(name, ())) if t in texts), "")
                reason, level = "" if result else describe(session, result), "error"
                if not result and not draft and result.reason == INVALID:
                    # No tick is a step between two choices, not a conflict
                    reason, level = "Tick at least one option.", "info"
                apply = Apply(len(draft), len(draft ^ chosen), bool(result), reason, last,
                              level)
        return Field(name=name, kind=kind, label=spec.label or variable.label or name,
                     hint=spec.hint, group=spec.group, others_label=spec.others_label,
                     text=display.text, editable=editable,
                     message=self._field_messages.get(name), options=tuple(rows),
                     search=search, total=total, unavailable=unavailable,
                     show_unavailable=show_unavailable, apply=apply, path=spec.path,
                     folder=spec.folder, pattern=spec.pattern, implied=implied,
                     suggested=suggested)

    def _tool_panel(self, stage, tool):
        """Return the panel of a stage's tool. In the finished stage the user returned to, its
        fields are not editable, and a run is a change."""
        config = self.config
        run = self._runs.get(stage)
        running = run is not None and run.state == RUNNING
        viewed, last = stage == self._viewing, stage == self._last_stage()
        actions = []
        for action, label in tool.actions:
            if not tool.shown(action, config) or last:
                # Once all stages are closed, the last stage's tool does not run again
                continue
            missing = tool.missing(action, config)
            available = tool.available(action, config)
            hint = (f"Set {self._labels(missing)} first." if missing else
                    "" if available else "Not available for these choices.")
            # An action with missing inputs stays enabled: a value typed last reaches the
            # session when the text box loses the focus, i.e., just before the click, and a
            # click with inputs still missing says which
            actions.append(Button(action, label, not running and available, hint))
        fields = tuple(dataclasses.replace(f, editable=not running and not viewed,
                                           message=self._field_messages.get(f.name))
                       for f in tool.fields(config))
        result = run.result if run is not None and run.result is not None else tool.result
        return ToolPanel(
            title=tool.title, actions=tuple(actions), fields=fields,
            state=run.state if run is not None else "idle",
            log=run.lines if run is not None else (),
            result=result.message if result is not None else "",
            result_ok=result.ok if result is not None else None,
            details=result.details if result is not None else None,
            links=tuple((text, str(path)) for text, path in (result.links if result else ())),
            can_cancel=running and tool.cancellable)


def _check_diagram(stage, diagram, categories, fields):
    """Raise ValueError if a diagram cannot be shown with the categories and fields of its
    stage's card: if a node's category is not among the categories, or a group of the fields
    has no node, which would leave its fields out of reach."""
    unknown = {n.category for n in diagram.nodes} - {c.name for c in categories} - {""}
    if unknown:
        raise ValueError(f"The diagram of {stage!r} has nodes of the categories "
                         f"{sorted(unknown)}, which are not among the categories.")
    missing = {f.group for f in fields if f.group} - {n.group for n in diagram.nodes}
    if missing:
        raise ValueError(f"The diagram of {stage!r} has no node for the groups "
                         f"{sorted(missing)}.")


def _prompt(stage, text, name, label, hint="", role="safe"):
    """Return a question in a stage's card that one button answers."""
    return Prompt(text, (Button(name, label, True, hint, role),), stage)


def _settable(fields):
    """Return the names that set(name, text) changes in fields, each with the name of its
    field: each field's name, and the name of each cell of a matrix (see cell_name)."""
    names = {}
    for field in fields:
        names[field.name] = field.name
        if field.kind == MATRIX:
            names.update((cell_name(field.name, row, column), field.name) for row in field.rows
                         for column in range(1, len(field.columns) + 1))
    return names


def _branch_headings(pipeline, presentation):
    """Return the headings of the branches each stage is in, outer first, by stage.

    A branch of a Choice gets the presentation's heading of its first stage, if there is one.
    """
    result = {}

    def walk(nodes, outer):
        for node in nodes:
            if isinstance(node, Stage):
                result[node.name] = outer
            elif isinstance(node, When):
                walk(node.pipeline, outer)
            elif isinstance(node, Choice):
                for when in node.whens:
                    names = [s.name for s in stages(when.pipeline)]
                    heading = presentation.heading(names[0]) if names else None
                    walk(when.pipeline, outer + ((heading,) if heading else ()))

    walk(pipeline, ())
    return result


def _error_text(error):
    """Return the message of an exception for the user: what to do, if the exception says so,
    or that it is an internal error."""
    if isinstance(error, SpecError):
        return f"The specification is not valid: {error}"
    if isinstance(error, OSError) and getattr(error, "filename", None):
        return f"{error.strerror or error}: {error.filename}. Check the file and try again."
    return (f"Internal error: {type(error).__name__}: {error}. The traceback is in the log; "
            f"please include it in an issue report.")
