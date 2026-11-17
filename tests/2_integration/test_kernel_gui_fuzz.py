"""Random walks through the kernel GUI's widgets on the CESM spec, as a user clicks, ticks,
types and goes back and forth, with checks after each step.

A step acts on a widget that the screen shows: it clicks a button, e.g., an option, Continue, a
stage's bar or Clear; ticks a checkbox; types into a text box, valid text or not; or picks a
path or a suggestion. Now and then it also acts on a widget of the screen before, as a click
that the browser sent before it got the new screen, or shows the screen again, as the GUI does
when a tool has news. Tools run only their quick actions, e.g., writing the mom6_forge
notebook or choosing no runoff map; generating files and creating the case take minutes, and
other tests run them. A tool's news is shown as it comes, through the event loop that the
controller is given, as in a notebook.

After each step: no exception, not even in a click handler, which ipywidgets would only log
(see tests.frontend_model.raise_widget_errors); no error in a log of the GUI's loggers; every
widget that the screen shows is open, i.e., has a comm, so the browser can show it; one open
card, which is the active stage's or that of a finished stage; while a stage is active,
something enabled that moves on, e.g., an option, Continue, Confirm or a tool's action, so
the user is never stuck; and the text adapter renders the screen.

A walk is seeded, so a failure replays: its message gives the seed and the steps. The regular
suite runs short walks; the slow tests (--all) run more and longer ones.
"""

import queue
import random
import traceback

import ipywidgets as w
import pytest

from ProConPy.frontends.controller import Intent
from ProConPy.frontends.ipywidgets.adapter import Adapter
from ProConPy.frontends.log import Log
from ProConPy.frontends.text import parse, render
from ProConPy.frontends.tools import RUNNING
from tests.frontend_model import widgets_in
from visualCaseGen.kernel_gui import LOGGERS, OTHER_LOGGERS
from visualCaseGen.tools.mom6_forge import required_files

pytestmark = pytest.mark.usefixtures("widget_errors_raise")

#: The tool actions that a walk may run, by stage: those that end in a moment.
QUICK_ACTIONS = frozenset({("NewOceanGrid", "launch"), ("RunoffToOceanMapping", "standard"),
                           ("RunoffToOceanMapping", "new"), ("RunoffToOceanMapping", "skip"),
                           ("Launch", "show")})

#: The texts typed into a field, by its kind: valid ones and some that are not.
TEXTS = {"pcp-number": ("10", "60", "30", "360", "160", "0", "-5", "abc", ""),
         "pcp-text": ("grid1", "lat", "lon", "two words", "")}

#: How often a kind of control is chosen (see kind), relative to the others; a kind that is
#: not listed has the weight 1.
WEIGHTS = {"pick": 6, "toggle": 3, "apply": 4, "set": 3, "use": 3, "suggest": 3,
           "browse": 2, "run": 2, "search": 0.3, "page": 0.3, "unavailable": 0.3, "show": 0.2,
           "level": 0.1, "cancel": 0.5, "button confirm": 4,
           "button continue": 4, "button change_confirmed": 2, "button cancel": 1.5,
           "button reopen": 1.5, "button revert": 0.5, "button start_over": 0.3}

#: The kinds of control that move on: a first value, Apply, Continue, Confirm, an answer that
#: makes a change, a quick tool action. A step chooses among them three times in four, when
#: there are some, so that a walk reaches the later stages; else among all.
FORWARD = frozenset({"pick", "toggle", "apply", "set", "use", "suggest", "browse", "run",
                     "button confirm", "button continue", "button change_confirmed"})


class Loop:
    """The notebook's event loop, as the controller uses it: a tool's thread queues its news
    (call_soon_threadsafe), and the walk runs it on its own thread, as the notebook does."""

    def __init__(self):
        self.news = queue.Queue()

    def call_soon_threadsafe(self, callback, *args):
        self.news.put((callback, args))

    def run(self, running):
        """Run the news as it comes while running() is true, and then the rest."""
        while True:
            try:
                callback, args = self.news.get(timeout=0.05)
            except queue.Empty:
                if not running():
                    return
                continue
            callback(*args)


def controls(adapter):
    """Return the controls that the screen shows and that a walk may use, as (key, widget)
    pairs: those enabled, and of a tool's actions, the quick ones."""
    return [(key, widget) for key, widget in adapter.controls()
            if not getattr(widget, "disabled", False)
            and not (key[0] == "run" and key[1:3] not in QUICK_ACTIONS)]


def kind(key, configuration):
    """Return the kind of a control: its first word, or "button" and a stage's button's name;
    an option or a text of a variable that has a value is a change, its kind followed by
    "again"; the others move on."""
    if key[0] == "button":
        return f"button {key[2]}"
    if key[0] in ("pick", "toggle", "set") and len(key) > 1 and key[1] in configuration:
        return f"{key[0]} again"
    return key[0]


def weight(kind):
    """Return how often a kind of control is chosen: a change of a value a fifth as often as
    a first value."""
    if kind.endswith(" again"):
        return WEIGHTS.get(kind[:-len(" again")], 1) / 5
    return WEIGHTS.get(kind, 1)


class Walk:
    """A random walk through the GUI's widgets, with its trace. Inside a with statement, the
    GUI's log keeps the records of the GUI's loggers at the level ERROR; at its end,
    the controller is closed and the log removed."""

    def __init__(self, cesm, seed, folder):
        self.loop = Loop()
        self.log = Log(LOGGERS, level="ERROR", also=OTHER_LOGGERS)
        self.controller = cesm.controller(log=self.log, loop=self.loop)
        self.adapter = Adapter(self.controller)
        self.rng, self.folder, self.paths = random.Random(seed), folder, 0
        self.seed, self.trace, self.before = seed, [], []

    def __enter__(self):
        self.log.attach()
        return self

    def __exit__(self, *exception):
        self.controller.close()
        self.log.detach()
        return False

    def fail(self, problem):
        """Fail with the seed, the steps and the problem."""
        steps = "\n".join(f"  {i}: {step}" for i, step in enumerate(self.trace))
        pytest.fail(f"seed {self.seed}, after the steps\n{steps}\n{problem}", pytrace=False)

    def running(self):
        """Return True while a tool runs."""
        runs = [self.controller.run_of(stage) for stage in self.controller.tools]
        return any(run is not None and run.state == RUNNING for run in runs)

    def do(self, text, act):
        """Note a step, described by text, and do it: act() acts as a user does. Then show a
        tool's news as it comes, as the notebook does. Fail with the trace if an exception is
        raised."""
        self.trace.append(text)
        try:
            act()
            if self.running():
                self.loop.run(self.running)
                self.trace.append("the tool's news shown")
        except Exception as error:
            self.fail(f"{type(error).__name__}: {error}\n{traceback.format_exc()}")

    def act(self, key, widget):
        """Return what a user does with a widget: a description and a function that does
        it."""
        rng = self.rng
        if isinstance(widget, w.Button):
            return f"click {key}", widget.click
        if isinstance(widget, w.Checkbox):
            value = not widget.value
            return f"tick {key} {value}", lambda: setattr(widget, "value", value)
        if isinstance(widget, (w.Dropdown, w.ToggleButtons)):
            value = rng.choice(list(widget.options))
            return f"choose {key} {value!r}", lambda: setattr(widget, "value", value)
        if isinstance(widget, w.Text):
            if key[0] == "search":
                text = rng.choice(("", "JRA", "B1850", "x"))
            else:
                kind = next((c for c in widget._dom_classes if c in TEXTS), "pcp-text")
                text = rng.choice(TEXTS[kind])
            return f"type {key} {text!r}", lambda: setattr(widget, "value", text)
        if key[0] == "browse":
            # What the user picks in the file explorer: a new folder, as for a case. An
            # explorer of existing files would not take a new path, so the intent is sent
            self.paths += 1
            path = str(self.folder / f"path{self.paths}")
            return f"pick path {key[1]} {path}", lambda: self.adapter.send(
                Intent.set(key[1], path))
        return f"skip {key} ({type(widget).__name__})", lambda: None

    def step(self):
        """Do one step, with a tool's news shown as it comes; then, now and then, show the
        screen again as the GUI does."""
        rng, adapter = self.rng, self.adapter
        now = controls(adapter)
        if self.before and rng.random() < 0.08:
            # A click that the browser sent before it got the new screen
            stale = [(k, x) for k, x in self.before if isinstance(x, w.Button)]
            if stale:
                key, widget = rng.choice(stale)
                self.do(f"late click {key}", widget.click)
                return
        if not now:
            self.trace.append("nothing to do")
            return
        # A kind of control by its weight, then one of them; mostly an option that is valid
        configuration = self.controller.session.configuration
        kinds = sorted({kind(k, configuration) for k, _ in now})
        forward = [k for k in kinds if k in FORWARD]
        if forward and rng.random() < 0.75:
            kinds = forward
        chosen = rng.choices(kinds, weights=[weight(k) for k in kinds])[0]
        some = [(k, x) for k, x in now if kind(k, configuration) == chosen]
        valid = [(k, x) for k, x in some if "pcp-invalid" not in x._dom_classes]
        key, widget = rng.choice(valid if valid and rng.random() < 0.85 else some)
        self.before = now
        self.do(*self.act(key, widget))
        if key[:3] == ("run", "NewOceanGrid", "launch") and rng.random() < 0.8:
            self.do("the notebook's files written", self.write_grid_files)
        if rng.random() < 0.1:
            self.do("screen shown again", lambda: adapter.render(self.controller.screen()))

    def write_grid_files(self):
        """Write the files that the mom6_forge notebook writes, empty, as a user who runs
        it."""
        config = {**self.controller.config,
                  "MB_ATTEMPT_ID": self.controller.tools["NewOceanGrid"].attempt_id}
        for path in required_files(config):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def check(self):
        """Check the log and the screen after a step."""
        errors = [r for r in self.log.records if r.level in ("ERROR", "CRITICAL")]
        if errors:
            self.fail(f"error in the log: {errors[0].message}\n{errors[0].details or ''}")
        closed = [type(x).__name__ for x in widgets_in(self.adapter.root) if x.comm is None]
        if closed:
            self.fail(f"the screen shows closed widgets: {closed}")
        screen = self.controller.screen()
        session = self.controller.session
        if screen.phase == "ready" and screen.view == "main" and screen.cards:
            focused = [c for c in screen.cards if c.focus]
            if len(focused) != 1:
                self.fail(f"open cards: {[c.stage for c in focused]}")
            if focused[0].stage != session.active and focused[0].state != "closed":
                self.fail(f"the open card is of {focused[0].stage}, which is "
                          f"{focused[0].state}, while {session.active} is active")
            if session.active is not None and not self.running():
                # Any action of a tool counts, also one that takes minutes, and so do the
                # click that returns to the active stage from a finished one, a click on the
                # node of a group without a value that still has a possible option, which shows
                # that option, and the search box of a list that its kept search empties, which
                # the user clears
                enabled = [k for k, x in self.adapter.controls()
                           if not getattr(x, "disabled", False)]
                back = ("button", session.active, "reopen")
                fields = focused[0].fields
                unset = {(focused[0].stage, f.group) for f in fields
                         if not f.text and any(r.valid is not False for r in f.options)}
                emptied = {("search", f.name) for f in fields if f.search and not f.options}
                if not any(kind(k, session.configuration) in FORWARD or k == back
                           or (k[0] == "show group" and k[1:] in unset) or k in emptied
                           for k in enabled):
                    self.fail(f"nothing moves on from {session.active}: "
                              f"{sorted({kind(k, session.configuration) for k in enabled})}")
        render(screen)


def walk(cesm, seed, steps, folder):
    """Walk the GUI with a seed for some steps, checking after each, and return the walk."""
    with Walk(cesm, seed, folder) as run:
        for _ in range(steps):
            run.step()
            run.check()
    return run


@pytest.mark.parametrize("seed", [1, 2])
def test_a_short_random_walk_keeps_the_screen_whole(cesm, seed, tmp_path, monkeypatch):
    """Short walks (see the module's description)."""
    monkeypatch.chdir(tmp_path)
    walk(cesm, seed, 40, tmp_path)


@pytest.mark.slow
@pytest.mark.parametrize("seed", range(10, 18))
def test_a_long_random_walk_keeps_the_screen_whole(cesm, seed, tmp_path, monkeypatch):
    """Longer walks (see the module's description)."""
    monkeypatch.chdir(tmp_path)
    walk(cesm, seed, 250, tmp_path)


def test_options_back_and_forth_then_a_tools_news(cesm, tmp_path, monkeypatch):
    """A user's back and forth, with the checks of a walk after each step: options for all
    models but WAV, whose option is then implied; back to ICE to untick its option; Continue;
    the grids; then the runoff map tool's actions, with their news shown as it comes."""
    monkeypatch.chdir(tmp_path)
    with Walk(cesm, 0, tmp_path) as run:
        adapter = run.adapter

        def send(line):
            run.do(line, lambda: adapter.send(parse(line)))
            run.check()

        for line in ("pick COMPSET_MODE Custom", "pick INITTIME 1850", "pick COMP_ATM cam",
                     "pick COMP_LND clm", "pick COMP_ICE cice", "pick COMP_OCN mom",
                     "pick COMP_ROF mosart", "pick COMP_GLC sglc", "pick COMP_WAV ww3",
                     "pick COMP_ATM_PHYS CAM60", "pick COMP_LND_PHYS CLM60",
                     "button ComponentPhysics continue"):
            send(line)
        for model, option in (("ATM", "(none)"), ("LND", "SP"), ("ICE", "CMIP6"),
                              ("OCN", "(none)"), ("ROF", "(none)")):
            send(f"toggle COMP_{model}_OPTION '{option}'")
            send(f"apply COMP_{model}_OPTION")
        assert "WAV options = (none)" in next(
            c for c in run.controller.screen().cards if c.focus).prompt.text
        send("toggle COMP_ICE_OPTION CMIP6")
        send("button ComponentOptions continue")
        assert run.controller.session.active == "Grid"
        for line in ("pick GRID_MODE Custom", f"set CUSTOM_GRID_PATH {tmp_path / 'grid'}",
                     "pick ATM_GRID 0.9x1.25", "pick OCN_GRID_MODE Standard",
                     "search OCN_GRID tx2_3v2", "pick OCN_GRID tx2_3v2",
                     "pick LND_GRID_MODE Standard", "pick LND_GRID 0.9x1.25"):
            send(line)
        # Implied values, e.g., the runoff grid, are shown before going on
        for _ in range(3):
            focus = next(c for c in run.controller.screen().cards if c.focus)
            if focus.stage == run.controller.session.active:
                break
            send(f"button {focus.stage} continue")
        assert focus.stage == "RunoffToOceanMapping"
        for action in ("skip", "new", "standard", "skip"):
            run.do(f"run {action}", lambda: adapter.control(
                "run", "RunoffToOceanMapping", action).click())
            run.check()
