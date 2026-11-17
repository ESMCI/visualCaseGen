"""Tests for the ipywidgets adapter of a session's frontend, on the model of
tests.frontend_model, driven as a user drives it: buttons are clicked, and values are entered
into fields. An exception in a click handler fails the test (see raise_widget_errors)."""

import logging
import re
import sys

import ipywidgets as w
import pytest
from z3 import Implies

from ProConPy.frontends.controller import ACCEPTED, NONE, REFUSED, Controller, Intent
from ProConPy.frontends.ipywidgets.adapter import Adapter
from ProConPy.frontends.ipywidgets.style import css
from ProConPy.frontends.log import Log
from ProConPy.frontends.screen import BUTTONS, CHECKBOX_LIST, PATH, TEXT, FieldSpec, Presentation
from ProConPy.frontends.startup import Startup
from ProConPy.frontends.tools import Tool, ToolResult
from ProConPy.kernel.spec import (Constraint, ExternalVar, OneOfVar, SomeOfVar, Spec, Stage)
from tests.frontend_model import (Command, changing_state, classes, controller, find,
                                  widgets_in)

pytestmark = pytest.mark.usefixtures("widget_errors_raise")


def gui(**kwargs):
    """Return the adapter of a new session of the model, whose Build stage runs a command
    that prints two lines. kwargs are further arguments of Controller, e.g., log."""
    tools = {"Build": Command([sys.executable, "-c", "print('one'); print('two')"])}
    return Adapter(controller(**{"tools": tools, **kwargs}))


def card_widget(adapter, stage):
    """Return the widget of a stage's card, by its class."""
    return find(adapter.root, f"pcp-stage-{stage}")


def texts(widget):
    """Return the texts of the HTML widgets inside a widget."""
    return [x.value for x in widgets_in(widget) if isinstance(x, w.HTML)]


def reach_domain(adapter):
    """Choose a custom model with simple physics and mass, and a whole domain, whose length
    is then implied."""
    adapter.control("pick", "kind", "custom").click()
    adapter.control("pick", "physics").value = "simple"
    adapter.control("toggle", "extras", "mass").value = True
    adapter.control("apply", "extras").click()
    adapter.control("pick", "extent", "whole").click()


def finish_domain(adapter):
    """Reach the domain, take its implied length and name it, which closes it."""
    reach_domain(adapter)
    adapter.control("use", "length").click()
    adapter.control("set", "name").value = "trial"


def rules(sheet):
    """Return the rules of a style sheet as {selector: {property: value}}. A rule with several
    selectors gives its properties to each, and a later rule adds to the properties of a
    selector, or overrides them. The selectors are in the order of their last rules, the
    order in which a rule wins over an earlier one of the same specificity. The rules in a
    media query count as rules; the steps of keyframes, which are named, not scoped, do
    not."""
    sheet = re.sub(r"@keyframes\s+[\w-]+\s*\{(?:[^{}]*\{[^{}]*\})*\s*\}", "", sheet)
    sheet = re.sub(r"@media[^{]*\{((?:[^{}]*\{[^{}]*\})*)\s*\}", r"\1", sheet)
    result = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet):
        properties = {}
        for declaration in body.split(";"):
            if declaration.strip():
                name, value = declaration.split(":", 1)
                properties[name.strip()] = " ".join(value.split())
        for selector in selectors.split(","):
            selector = " ".join(selector.split())
            result[selector] = {**result.pop(selector, {}), **properties}
    return result


def test_buttons_show_validity_by_style():
    """Options are buttons; the chosen one and an invalid one are told apart by their classes,
    never by their text, and the reason of an invalid one is shown on a click. A long list
    shows its unavailable options once asked."""
    adapter = gui()
    adapter.control("pick", "kind", "standard").click()
    assert adapter.controller.session.active == "Preset"
    with pytest.raises(KeyError):
        adapter.control("pick", "preset", "p13")
    show = adapter.control("unavailable", "preset")
    assert show.description == "Show 1 unavailable"
    show.click()
    retired = adapter.control("pick", "preset", "p13")
    assert "pcp-invalid" in classes(retired) and retired.description == "p13"
    retired.click()
    assert adapter.outcome.kind == REFUSED and "Preset p13 is retired" in adapter.outcome.message
    # The reason is framed below the field
    alert = find(card_widget(adapter, "Preset"), "pcp-alert")
    assert "pcp-alert-error" in classes(alert)
    assert any("Preset p13 is retired" in text for text in texts(alert))
    adapter.control("pick", "preset", "p02").click()
    assert adapter.controller.session.configuration["preset"] == "p02"


def test_an_option_table_searches_and_pages():
    """A long list has a search field and a button that shows all of it."""
    adapter = gui()
    adapter.control("pick", "kind", "standard").click()
    page = adapter.control("page", "preset")
    assert page.description == "Show all 19"
    page.click()
    adapter.control("pick", "preset", "p20")
    adapter.control("search", "preset").value = '"number 1"'
    adapter.control("pick", "preset", "p19")
    with pytest.raises(KeyError):
        adapter.control("pick", "preset", "p02")


def test_a_checkbox_list_applies_its_draft():
    """Ticks make a draft, and the line of the option ticked last has the Finalize button:
    disabled, with the reason below the line, while the session refuses the draft, and
    green and enabled once it accepts it."""
    adapter = gui()
    adapter.control("pick", "kind", "custom").click()
    adapter.control("pick", "physics").value = "simple"
    with pytest.raises(KeyError):
        adapter.control("apply", "extras")

    def line(option):
        check = adapter.control("toggle", "extras", option)
        return next(x for x in widgets_in(card_widget(adapter, "Extras"))
                    if "pcp-check-line" in classes(x) and check in list(widgets_in(x)))

    adapter.control("toggle", "extras", "heat").value = True
    apply = adapter.control("apply", "extras")
    assert apply.disabled and apply.description == "Finalize selection (1)"
    assert apply in list(widgets_in(line("heat")))
    assert any("energy or mass" in t for t in texts(find(line("heat"), "pcp-alert")))
    adapter.control("toggle", "extras", "energy").value = True
    apply = adapter.control("apply", "extras")
    assert not apply.disabled and "pcp-button-safe" in classes(apply)
    assert apply.description == "Finalize selection (2)"
    assert apply in list(widgets_in(line("energy")))
    assert find(card_widget(adapter, "Extras"), "pcp-alert") is None
    apply.click()
    assert adapter.controller.session.configuration["extras"] == frozenset({"heat", "energy"})


def test_a_refused_text_is_restored():
    """A refused text goes back to the value, with the message at the field; an implied
    number has a button that uses it."""
    adapter = gui()
    reach_domain(adapter)
    adapter.control("set", "name").value = "two words"
    assert adapter.outcome.kind == REFUSED
    assert adapter.control("set", "name").value == ""
    use = adapter.control("use", "length")
    assert use.description == "Use 360.0"
    use.click()
    assert adapter.controller.session.configuration["length"] == 360.0
    assert adapter.control("set", "length").value == "360.0"


def test_a_tool_runs_and_confirms_its_stage():
    """The tool's button runs it, and its output appears in its panel. Confirm is a green
    button below a question, enabled: before the run, it is refused and the frame turns red;
    after it, Confirm closes the stage."""
    adapter = gui()
    finish_domain(adapter)
    confirm = adapter.control("button", "Build", "confirm")
    assert not confirm.disabled and "pcp-button-safe" in classes(confirm)
    confirm.click()
    assert adapter.outcome.kind == REFUSED
    prompt = find(card_widget(adapter, "Build"), "pcp-prompt")
    assert "pcp-prompt-danger" in classes(prompt)
    adapter.control("run", "Build", "run").click()
    adapter.render(adapter.controller.wait_for_tool("Build", timeout=30))
    assert "one\ntwo" in find(card_widget(adapter, "Build"), "pcp-log").value
    adapter.control("button", "Build", "confirm").click()
    assert adapter.outcome.kind == ACCEPTED and adapter.controller.session.active == "Output"


def test_a_tool_panel_is_a_section_and_opens_its_document(tmp_path, monkeypatch):
    """A tool's panel is a plain section, not a question, with its actions centered below,
    green; a document that its run asks to open is opened once, by a script in a hidden
    output, by its path from the notebook's folder."""
    monkeypatch.chdir(tmp_path)

    class Writer(Tool):
        def __init__(self):
            super().__init__("writer", "Writer", ("name",), actions=(("write", "Write"),))

        def run(self, action, config, log, cancel):
            path = tmp_path / "out.ipynb"
            path.write_text("{}")
            return ToolResult(True, "Wrote it.", links=(("Open it", str(path)),),
                              open=str(path))

    adapter = gui(tools={"Build": Writer()})
    finish_domain(adapter)
    panel = find(card_widget(adapter, "Build"), "pcp-tool")
    assert "pcp-prompt" not in classes(panel)
    write = adapter.control("run", "Build", "write")
    assert write in find(panel, "pcp-prompt-buttons").children
    assert "pcp-button-safe" in classes(write)
    write.click()
    adapter.render(adapter.controller.wait_for_tool("Build", timeout=30))
    assert adapter.opened == ["out.ipynb"]
    assert find(adapter.root, "pcp-scripts").outputs == ()
    adapter.render(adapter.controller.screen())
    assert len(adapter.opened) == 1


def test_the_header_counts_warnings_and_errors():
    """The header's one button counts the warnings and errors since the log was read, and
    opens the help, which shows the log; once read, the button is Help again. The header has
    the title and the button on one line, and no status line."""
    log = Log(("ProConPy",), level="INFO")
    log.attach()
    try:
        adapter = gui(log=log)
        logging.getLogger("ProConPy.example").warning("a warning")
        logging.getLogger("ProConPy.example").error("an error")
        adapter.control("pick", "kind", "custom").click()
        title, counts = find(adapter.root, "pcp-header").children
        assert title.value == "Model" and counts is adapter.control("show", "help")
        assert counts.description == "1 warning, 1 error"
        assert {"pcp-counts", "pcp-counts-error"} <= classes(counts)
        counts.click()
        assert "an error" in adapter.controller.screen().log[-1].message
        adapter.control("show", "main").click()
        assert [c.description for c in find(adapter.root, "pcp-header").children[1:]] == [
            "Help"]
    finally:
        log.detach()


def test_controls_are_the_shown_widgets_that_send_intents():
    """controls() lists the widgets that the screen shows and that send intents, by their
    keys, in the order of the screen; a widget the screen no longer shows is not one."""
    adapter = gui()
    keys = [key for key, _ in adapter.controls()]
    assert keys == [("show", "help"), ("pick", "kind", "standard"), ("pick", "kind", "custom")]
    assert all(adapter.control(*key) is widget for key, widget in adapter.controls())
    adapter.control("pick", "kind", "standard").click()
    keys = [key for key, _ in adapter.controls()]
    assert ("pick", "kind", "standard") not in keys
    assert keys[:3] == [("show", "help"), ("entry", "Kind"), ("button", "Kind", "reopen")]
    assert ("pick", "preset", "p01") in keys


def test_a_card_of_groups_without_a_diagram_names_its_groups():
    """A card whose fields all have groups, without a diagram, shows one group's fields below
    a row of the groups' names and values. A click on a name shows that group, which stays
    shown while the user ticks there; once its value changes, the next group without a value
    is shown."""
    first = SomeOfVar("first", ("a", "b"), separator="+")
    second = SomeOfVar("second", ("c", "d"), separator="+")
    third = SomeOfVar("third", ("e", "f"), separator="+")
    spec = Spec([first, second, third], [], [], [Stage("Options", ["first", "second", "third"])])

    class Groups(Presentation):
        def field(self, session, name):
            return FieldSpec(kind=CHECKBOX_LIST, group=name.upper())

    adapter = Adapter(controller(spec, presentation=Groups()))

    def names():
        return [(b.description, "pcp-selected" in classes(b))
                for b in find(adapter.root, "pcp-group-names").children]

    def shown():
        return {key[1] for key, _ in adapter.controls() if key[0] == "toggle"}

    assert names() == [("FIRST: not set", True), ("SECOND: not set", False),
                       ("THIRD: not set", False)]
    assert shown() == {"first"}
    adapter.control("show group", "Options", "THIRD").click()
    adapter.control("toggle", "third", "e").value = True
    assert shown() == {"third"}
    assert names()[2] == ("THIRD: not set (changes to apply)", True)
    adapter.control("apply", "third").click()
    assert shown() == {"first"} and names()[2] == ("THIRD: e", False)


def test_unchanged_parts_keep_their_widgets():
    """A part of the screen that did not change keeps its widget, and building widgets sends
    no intent."""
    adapter = gui()
    sent = []
    handle = adapter.controller.handle
    adapter.controller.handle = lambda intent: sent.append(intent) or handle(intent)
    adapter.control("pick", "kind", "custom").click()
    adapter.control("pick", "physics").value = "simple"
    # The Kind card is no longer the one just folded; ticking a box changes only Extras
    kind_card = card_widget(adapter, "Kind")
    adapter.control("toggle", "extras", "heat").value = True
    assert card_widget(adapter, "Kind") is kind_card
    assert len(sent) == 3
    # The controls of the cards are reachable again after the help
    adapter.control("show", "help").click()
    adapter.control("show", "main").click()
    assert adapter.control("toggle", "extras", "heat").value is True


def test_cards_fold_and_back_goes_one_stage_back():
    """A finished stage is a folded card with Return here; the current stage's card says so
    in its header and has Back, which steps back one stage."""
    adapter = gui()
    adapter.control("pick", "kind", "custom").click()
    kind = card_widget(adapter, "Kind")
    assert "pcp-card-closed" in classes(kind)
    # The folded card's bar is a button: its transparent button covers the bar
    bar = find(kind, "pcp-bar")
    reopen = adapter.control("button", "Kind", "reopen")
    assert reopen in bar.children and "pcp-bar-button" in classes(reopen)
    physics = card_widget(adapter, "Physics")
    assert "pcp-card-active" in classes(physics)
    assert "Current step: Physics" in find(physics, "pcp-card-header-title").value
    adapter.control("button", "Physics", "back").click()
    assert adapter.outcome.kind == ACCEPTED and adapter.controller.session.active == "Kind"


def test_returning_to_a_stage_from_the_overview():
    """A closed entry of the overview shows its stage's card open with its values, and folds
    the current card. A change there asks in a red frame, with a red Change and a green
    Cancel centered below the question; Cancel puts the field back; the folded current card's
    Return here goes back."""
    adapter = gui()
    reach_domain(adapter)
    adapter.control("entry", "Physics").click()
    physics, domain = card_widget(adapter, "Physics"), card_widget(adapter, "Domain")
    assert "pcp-card-active" in classes(physics)
    assert "Finished step: Physics" in find(physics, "pcp-card-header-title").value
    assert {"pcp-card-closed", "pcp-card-current"} <= classes(domain)
    assert adapter.controller.session.active == "Domain"
    dropdown = adapter.control("pick", "physics")
    assert dropdown.value == "simple" and not dropdown.disabled
    dropdown.value = "complex"
    prompt = find(card_widget(adapter, "Physics"), "pcp-prompt")
    assert "pcp-prompt-danger" in classes(prompt)
    assert any("clears your choices" in text for text in texts(prompt))
    change, cancel = find(prompt, "pcp-prompt-buttons").children
    assert (change.description, cancel.description) == ("Change", "Cancel")
    assert "pcp-button-danger" in classes(change) and "pcp-button-safe" in classes(cancel)
    adapter.control("button", "Physics", "cancel").click()
    assert adapter.control("pick", "physics").value == "simple"
    adapter.control("button", "Domain", "reopen").click()
    assert "pcp-card-active" in classes(card_widget(adapter, "Domain"))
    assert "pcp-card-closed" in classes(card_widget(adapter, "Physics"))
    adapter.control("entry", "Physics").click()
    adapter.control("pick", "physics").value = "complex"
    adapter.control("button", "Physics", "change_confirmed").click()
    assert adapter.controller.session.configuration["physics"] == "complex"


def test_a_click_reuses_the_named_widgets_and_closes_the_unused():
    """A click that changes a field reuses its widgets by name; the widgets that a build no
    longer uses are closed at the next render, and their events are ignored until then,
    e.g., a click that the browser sent before it got the new screen."""
    adapter = gui()
    standard = adapter.control("pick", "kind", "standard")
    standard.click()
    # The Kind card folded: the buttons of its options are dropped, still open
    outcome = adapter.outcome
    assert standard.comm is not None
    standard.click()
    assert adapter.outcome is outcome and adapter.controller.session.active == "Preset"
    page = adapter.control("page", "preset")
    p01 = adapter.control("pick", "preset", "p01")
    page.click()
    assert standard.comm is None
    # The rows keep their buttons
    assert adapter.control("pick", "preset", "p01") is p01 and p01.comm is not None
    assert adapter.control("page", "preset").description == "Show fewer"


def record(monkeypatch):
    """Return a list that records, from now on, ("children", box) for each message that
    changes a box's children, and ("close", widget) for each widget closed."""
    log = []
    send, close = w.Widget._send, w.Widget.close

    def recording_send(widget, msg, buffers=None):
        if "children" in msg.get("state", {}):
            log.append(("children", widget))
        return send(widget, msg, buffers)

    def recording_close(widget):
        if widget.comm is not None:
            log.append(("close", widget))
        return close(widget)

    monkeypatch.setattr(w.Widget, "_send", recording_send)
    monkeypatch.setattr(w.Widget, "close", recording_close)
    return log


def test_a_stage_change_reaches_the_browser_in_one_message(monkeypatch):
    """When a stage closes and the next opens, and when the user returns to a stage or to
    the current one, the list of cards changes in one message, and the widgets closed are
    none that the screen shows: those dropped are closed at the next render. So the browser
    never shows a half-changed list of cards. A click inside a stage, and a question there,
    leave the list as it is."""
    adapter = gui()
    body = adapter.root.children[-1]
    overview = find(body, "pcp-overview")
    log = record(monkeypatch)
    steps = [
        # Kind folds, and Physics opens in the group of the custom model
        (True, lambda: adapter.control("pick", "kind", "custom").click()),
        # Physics folds, and Extras opens
        (True, lambda: setattr(adapter.control("pick", "physics"), "value", "simple")),
        (False, lambda: setattr(adapter.control("toggle", "extras", "mass"), "value", True)),
        # Extras folds, and Domain opens after the group
        (True, lambda: adapter.control("apply", "extras").click()),
        (False, lambda: adapter.control("pick", "extent", "whole").click()),
        # Physics opens and Domain folds; a change there asks; Domain opens again
        (True, lambda: adapter.control("entry", "Physics").click()),
        (False, lambda: setattr(adapter.control("pick", "physics"), "value", "complex")),
        (False, lambda: adapter.control("button", "Physics", "cancel").click()),
        (True, lambda: adapter.control("button", "Domain", "reopen").click()),
    ]
    for changes_stage, act in steps:
        log.clear()
        act()
        assert adapter.outcome.kind in (ACCEPTED, NONE)
        boxes = [widget for kind, widget in log if kind == "children" and widget is not overview]
        if not changes_stage:
            assert body not in boxes
            continue
        assert boxes == [body]
        shown = {id(x) for x in widgets_in(adapter.root)}
        assert not any(id(x) in shown for kind, x in log if kind == "close")
    assert adapter.root.children[-1] is body


def test_a_render_that_fails_is_followed_by_a_whole_new_screen(monkeypatch):
    """After a render fails halfway, e.g., a part raises, the next render builds every part
    from new widgets; the widgets of the screen shown until then are closed at the render
    after it, and the screen never shows a closed widget."""
    adapter = gui()
    adapter.control("pick", "kind", "custom").click()
    old = adapter.control("pick", "physics")
    card = Adapter._card
    calls = []

    def failing(self, part):
        calls.append(part.stage)
        if len(calls) == 1:
            raise RuntimeError("a part failed")
        return card(self, part)

    monkeypatch.setattr(Adapter, "_card", failing)
    with pytest.raises(RuntimeError):
        old.value = "simple"
    monkeypatch.setattr(Adapter, "_card", card)
    adapter.render(adapter.controller.screen())
    assert old.comm is not None and all(x.comm is not None for x in widgets_in(adapter.root))
    toggle = adapter.control("toggle", "extras", "mass")
    toggle.value = True
    assert adapter.outcome.kind == NONE and old.comm is None
    assert all(x.comm is not None for x in widgets_in(adapter.root))


def test_the_message_of_another_group_is_below_the_shown_group():
    """The message of a field of a group that is not shown, e.g., why a script's choice was
    refused, is framed below the shown group's fields."""
    a, b = OneOfVar("a", ("x", "y")), OneOfVar("b", ("p", "q"))
    spec = Spec([a, b], [Constraint("x needs p", Implies(a == "x", b == "p"), "x needs p.")],
                [], [Stage("Pair", ["a", "b"])])

    class Groups(Presentation):
        def field(self, session, name):
            return FieldSpec(kind=BUTTONS, group=name.upper())

    adapter = Adapter(controller(spec, presentation=Groups()))
    adapter.control("show group", "Pair", "B").click()
    adapter.control("pick", "b", "q").click()
    adapter.control("show group", "Pair", "B").click()
    assert adapter.send(Intent.pick("a", "x")).kind == REFUSED
    panel = find(card_widget(adapter, "Pair"), "pcp-group-panel")
    alert = find(panel, "pcp-alert")
    assert any("x needs p" in text for text in texts(alert))
    assert adapter.control("pick", "b", "q") in list(widgets_in(panel))
    with pytest.raises(KeyError):
        adapter.control("pick", "a", "x")


def test_the_startup_phases_are_listed_once_started():
    """Before the start, the panel greets the user; the phases are listed once started."""
    adapter = Adapter(Controller(startup=Startup([("catalog", lambda results: None)]),
                                 title="Model"))
    assert [t for t in texts(find(adapter.root, "pcp-card")) if "Welcome" in t]
    assert len(texts(find(adapter.root, "pcp-card"))) == 1


def test_a_failed_startup_shows_the_phase_and_details():
    """A phase that raises leaves the startup panel with its name, the message, the details
    and a button to try again."""
    def broken(results):
        raise ValueError("the catalog is empty")

    adapter = Adapter(Controller(startup=Startup([("catalog", broken)]), title="Model"))
    adapter.control("start").click()
    panel = find(adapter.root, "pcp-card")
    assert any("the catalog is empty" in t and "catalog" in t for t in texts(panel))
    assert any(isinstance(c, w.Accordion) for c in panel.children)
    assert adapter.control("start").description == "Try again"


def test_the_notebook_scrolls_to_the_card_with_the_focus():
    """When the focus moves to another card, e.g., the next stage's after a stage is finished,
    a script in the hidden output scrolls to that card, found by its class; the first screen,
    the help and a change that keeps the focus scroll nowhere."""
    adapter = gui()
    assert adapter.scrolled == []
    adapter.control("pick", "kind", "custom").click()
    assert adapter.scrolled == ["Physics"]
    assert {"pcp-card-active", "pcp-focus-Physics"} <= classes(card_widget(adapter, "Physics"))
    adapter.control("show", "help").click()
    adapter.control("show", "main").click()
    adapter.control("pick", "physics").value = "simple"
    adapter.control("toggle", "extras", "mass").value = True
    assert adapter.scrolled == ["Physics", "Extras"]


def test_a_lists_title_row_says_what_it_leaves_out():
    """A list's title row has its label, its value once it has one, and, when the list leaves
    options out, how many it shows, on one line, above a dim line; a list without a value
    shows no placeholder."""
    adapter = gui()
    adapter.control("pick", "kind", "standard").click()
    assert "(none)" not in texts(adapter.root)
    row = find(card_widget(adapter, "Preset"), "pcp-list-title")
    assert "pcp-row" in classes(row) and texts(row) == [
        "preset", "16 of 19 shown, 1 unavailable hidden"]
    assert [c.description for c in row.children if isinstance(c, w.Button)] == [
        "Show 1 unavailable"]
    # Back in the stage, the list has a value
    adapter.control("pick", "preset", "p03").click()
    adapter.control("entry", "Preset").click()
    assert adapter.controller.session.active == "Preset"
    row = find(card_widget(adapter, "Preset"), "pcp-list-title")
    assert texts(row)[:2] == ["preset", "p03"] and "pcp-value" in classes(row.children[1])


def test_the_help_shows_the_log():
    """The header has Help alone without warnings or errors; the help shows the log, with a
    level switch, and its button closes it."""
    adapter = gui()
    assert [c.description for c in find(adapter.root, "pcp-header").children[1:]] == ["Help"]
    adapter.control("show", "help").click()
    assert adapter.control("show", "main").description == "Close help"
    assert adapter.control("level").value == "INFO"
    assert "No records." in find(adapter.root, "pcp-log").value
    # The log as text, to copy, is a text area whose size the style sheet sets
    assert isinstance(find(adapter.root, "pcp-copy"), w.Textarea)
    adapter.control("level").value = "DEBUG"
    assert adapter.controller.screen().log_level == "INFO"  # no log was given


def test_the_style_sheet_is_scoped_and_uses_the_theme():
    """Every rule of the style sheet is scoped to the GUI, and every color is a JupyterLab
    variable with a fallback. A question looks like a dialog that came up: centered, raised,
    and with a red top edge if an answer clears choices. An error or a warning looks the
    same, below its field on the left or centered in the card. A tool's panel is a plain
    section, and a list's title row has a dim line below it. A transparent button that has
    the keyboard focus, over a node or an option's card, shows a ring."""
    s = ".pcp-gui-test"
    sheet = css(s[1:])
    found = rules(sheet)
    assert found and all(selector == s or selector.startswith(s + " ") for selector in found)
    assert all(name.startswith("pcp-") for name in re.findall(r"@keyframes\s+([\w-]+)", sheet))
    outside = re.sub(r"var\(--jp-[\w-]+,\s*(?:[^()]|\([^()]*\))*\)", "", sheet)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(", outside)
    prompt, danger = found[f"{s} .pcp-prompt"], found[f"{s} .pcp-prompt-danger"]
    assert prompt["align-self"] == "center" and prompt["box-shadow"].startswith(
        "var(--jp-elevation-z8, ")
    assert prompt["border-top"].startswith("3px solid var(--jp-brand-color1, ")
    assert danger["border-top-color"].startswith("var(--jp-error-color1, ")
    alert, card = found[f"{s} .pcp-alert"], found[f"{s} .pcp-alert-card"]
    assert alert["align-self"] == "flex-start" and card["align-self"] == "center"
    assert alert["box-shadow"] == prompt["box-shadow"]
    # The card's alert is centered, since its rule comes after the alert's
    assert list(found).index(f"{s} .pcp-alert-card") > list(found).index(f"{s} .pcp-alert")
    assert found[f"{s} .pcp-alert-warning"]["border-top-color"].startswith(
        "var(--jp-warn-color1, ")
    assert found[f"{s} .pcp-tool"]["border"].startswith("1px solid var(--jp-border-color1, ")
    assert found[f"{s} .pcp-list-title"]["border-bottom"].startswith(
        "1px solid var(--jp-border-color2, ")
    for focused in (".pcp-diagram .pcp-node-button:focus-visible",
                    ".pcp-choice:has(.pcp-cover:focus-visible)"):
        assert found[f"{s} {focused}"]["outline"].startswith("3px solid var(--jp-")


@pytest.mark.parametrize("name", ["adapter", "style"])
def test_the_adapter_keeps_no_module_or_class_state(name):
    """No module of the adapter and no class in it holds a value that can change."""
    assert changing_state(f"ProConPy.frontends.ipywidgets.{name}") == []


def test_a_suggestion_is_a_button_that_sets_the_value(tmp_path):
    """A field without a value shows the presentation's suggestion as a button, below a file
    explorer or beside a text box; a click sets the value, and the button goes away."""
    class Suggesting(Presentation):
        def field(self, session, name):
            if name == "folder":
                return FieldSpec(kind=PATH, path="new", folder=str(tmp_path))
            return FieldSpec(kind=TEXT)

        def suggestions(self, session, stage):
            return {"folder": str(tmp_path / "run"), "log": "run.log"}

    spec = Spec([ExternalVar("folder"), ExternalVar("log")], [], [],
                [Stage("Output", ["folder", "log"])])
    adapter = Adapter(controller(spec, presentation=Suggesting()))
    button = adapter.control("suggest", "folder")
    assert button.description == f"Use {tmp_path / 'run'}"
    assert "folder" not in adapter.controller.session.configuration
    button.click()
    assert adapter.controller.session.configuration["folder"] == str(tmp_path / "run")
    with pytest.raises(KeyError):
        adapter.control("suggest", "folder")
    adapter.control("suggest", "log").click()
    assert adapter.controller.session.configuration["log"] == "run.log"


def test_a_path_field_is_a_file_explorer(tmp_path):
    """A path field is a file explorer, open while no path is chosen; choosing a path sets the
    variable. An explorer that the screen dropped ignores a late choice, as other widgets do,
    and is closed at the next render without the layout it shares with other explorers."""
    filechooser = pytest.importorskip("ipyfilechooser")

    class Paths(Presentation):
        def field(self, session, name):
            return FieldSpec(kind=PATH, path="new", folder=str(tmp_path), hint="A new folder:")

    spec = Spec([ExternalVar("folder"), ExternalVar("log")], [], [],
                [Stage("Output", ["folder", "log"])])
    adapter = Adapter(controller(spec, presentation=Paths()))
    chooser = adapter.control("browse", "folder")
    # ipyfilechooser 0.6 tells whether its dialog is open only through the private grid box,
    # and the adapter opens it through the private _show_dialog
    assert isinstance(chooser, filechooser.FileChooser) and chooser._gb.layout.display is None
    with pytest.raises(KeyError):
        adapter.control("set", "folder")
    chooser.value = str(tmp_path / "case1")
    assert adapter.outcome.kind == ACCEPTED
    assert adapter.controller.session.configuration["folder"] == str(tmp_path / "case1")
    # The first explorer was dropped: a late choice there is ignored
    outcome = adapter.outcome
    chooser.value = str(tmp_path / "late")
    assert adapter.outcome is outcome
    assert adapter.controller.session.configuration["folder"] == str(tmp_path / "case1")
    # Choosing again builds a new explorer after the first one was closed; the explorers
    # share a layout, which stays open
    adapter.control("browse", "folder").value = str(tmp_path / "case2")
    assert chooser.comm is None and chooser.layout.comm is not None
    adapter.control("browse", "folder").value = str(tmp_path / "case3")
    assert adapter.controller.session.configuration["folder"] == str(tmp_path / "case3")


def test_a_diagram_shows_one_group_at_a_time_and_leads_to_the_next():
    """A stage with a diagram shows the fields of one group next to it: at first the first
    group that needs a value, then the one whose node the user clicks, kept while it keeps its
    value; once the user gives it a new value, the next group that needs one, a group with an
    implied value last, since the user still sets it. The options are
    cards in one column per category; a category whose options are all unavailable is a line
    of small buttons. The drawing colors each node and link by the category of its value."""
    from tests.frontend_model import TrioPresentation, trio_spec
    adapter = Adapter(controller(trio_spec(), presentation=TrioPresentation()))

    def shown():
        return {key[1] for key, _ in adapter.controls() if key[0] == "pick"}

    assert shown() == {"a"}
    assert {key for key, _ in adapter.controls() if key[0] == "show group"} == {
        ("show group", "Trio", g) for g in "ABC"}
    adapter.control("show group", "Trio", "C").click()
    assert shown() == {"c"} and adapter.outcome.kind == NONE
    adapter.control("show group", "Trio", "A").click()
    adapter.control("pick", "a", "y").click()
    assert shown() == {"b"}
    adapter.control("pick", "b", "q").click()
    # c's only valid value, n, is implied, and the user sets it
    assert shown() == {"c"}
    adapter.control("show group", "Trio", "B").click()
    drawing = find(adapter.root, "pcp-diagram-drawing").value
    # One lane into the hub for each node with a fake value; c's implied value is not drawn
    assert drawing.count('class="pcp-link pcp-flow pcp-cat-1"') == 2
    assert drawing.count('class="pcp-node pcp-node-unset"') == 1
    adapter.control("show group", "Trio", "A").click()
    columns = find(adapter.root, "pcp-choice-columns")
    headers = [x.value for x in widgets_in(columns) if "pcp-choice-header" in classes(x)]
    assert headers == ['<b title="reads data.">Fake</b>']
    unavailable = find(adapter.root, "pcp-unavailable-row")
    assert adapter.control("pick", "a", "x") in list(widgets_in(unavailable))
    caption = find(adapter.root, "pcp-caption").value
    assert '<span class="pcp-segment pcp-cat-1">y</span>' in caption


def test_a_diagram_places_its_nodes_or_puts_them_on_a_ring():
    """Nodes without places are on an even ring, the first at the top; a node with a place is
    there, in shares of the reach, and a place beyond it is refused. A diagram with more
    categories than the theme shows is refused, not drawn with a category unstyled, and so is
    a node whose category is not among the categories."""
    from ProConPy.frontends.ipywidgets import diagram as drawing
    from ProConPy.frontends.screen import Category, Diagram, Node
    from ProConPy.frontends.theme import CATEGORY_STRENGTHS
    from tests.frontend_model import TrioPresentation, trio_spec
    cx, cy = drawing.CENTER
    ring = drawing.node_centers([Node(g, g) for g in "ABCD"])
    assert ring[0] == pytest.approx((cx, cy - drawing.REACH[1]))
    assert ring[1] == pytest.approx((cx + drawing.REACH[0], cy))
    placed = drawing.node_centers([Node("A", "A", place=(0.5, -1))])
    assert placed[0] == pytest.approx((cx + drawing.REACH[0] / 2, cy + drawing.REACH[1]))
    with pytest.raises(ValueError, match="not within -1 and 1"):
        drawing.node_centers([Node("A", "A", place=(1.2, 0))])

    class Crowded(TrioPresentation):
        def categories(self):
            return self.CATEGORIES + tuple(Category(f"k{i}", f"K{i}")
                                           for i in range(len(CATEGORY_STRENGTHS)))

    with pytest.raises(ValueError, match="at most"):
        Adapter(controller(trio_spec(), presentation=Crowded()))
    with pytest.raises(ValueError, match="not among the categories"):
        drawing.svg(Diagram("Hub", (Node("A", "A", "x", category="zzz"),)), (), None, "u")


def test_the_ids_of_the_arrows_are_safe_for_any_stage_name():
    """A stage's name may hold a space, e.g., "Two words", which would break the references
    to the arrows of its diagram, so the ids of the arrows hold letters, digits, "_" and "-"
    only, and each link's arrow is one of the markers."""
    from tests.frontend_model import TrioPresentation, trio_spec
    adapter = Adapter(controller(trio_spec("Two words"), presentation=TrioPresentation()))
    adapter.control("pick", "a", "y").click()
    drawing = find(adapter.root, "pcp-diagram-drawing").value
    ids = set(re.findall(r'<marker id="([^"]*)"', drawing))
    used = set(re.findall(r'marker-end="url\(#([^)]*)\)"', drawing))
    assert used and used <= ids
    assert all(re.fullmatch(r"[A-Za-z0-9_-]+", i) for i in ids)


def test_a_diagram_needs_a_node_for_the_shown_group():
    """A diagram without a node for the group its card shows is refused when the screen is
    built, with the stage and the group named."""
    import dataclasses

    from tests.frontend_model import TrioPresentation, trio_spec

    class Partial(TrioPresentation):
        def diagram(self, session, stage):
            whole = super().diagram(session, stage)
            return dataclasses.replace(whole, nodes=whole.nodes[1:])

    with pytest.raises(ValueError, match="diagram of 'Trio' has no node for the group 'A'"):
        Adapter(controller(trio_spec(), presentation=Partial()))


def test_the_options_without_a_category_come_first_under_their_heading():
    """The options without a category, e.g., "any" of a filter, are wide cards above the
    columns of the categories, under the field's others_label."""
    import dataclasses

    from tests.frontend_model import TrioPresentation, trio_spec

    class Wild(TrioPresentation):
        def option_categories(self, session, name):
            return {k: v for k, v in self.KINDS.items() if k != "y"}

        def field(self, session, name):
            return dataclasses.replace(super().field(session, name), others_label="Wild")

    adapter = Adapter(controller(trio_spec(), presentation=Wild()))
    others = find(adapter.root, "pcp-choice-others")
    inside = list(widgets_in(others))
    assert [x.value for x in inside if "pcp-choice-header" in classes(x)] == ["<b>Wild</b>"]
    assert adapter.control("pick", "a", "y") in inside
    columns = find(adapter.root, "pcp-choice-columns")
    assert adapter.control("pick", "a", "y") not in list(widgets_in(columns))
    parent = next(x for x in widgets_in(adapter.root)
                  if isinstance(x, w.Box) and others in x.children)
    assert parent.children.index(others) < parent.children.index(columns)


def test_the_option_ticked_last_has_the_finalize_button():
    """Next to a diagram, the option of a checkbox list ticked last of those still ticked has
    the button that applies all the ticks, with their number; the button moves with the next
    tick, and back once that one is unticked. Ticks that conflict disable it, with the reason
    under that option's line."""
    from z3 import And, Not

    from ProConPy.frontends.screen import Diagram, Node
    from ProConPy.kernel.spec import Has
    s = SomeOfVar("s", ("a", "b", "c"))
    spec = Spec([s], [Constraint("not a with c", Not(And(Has(s, "a"), Has(s, "c"))),
                                 "Not a with c.")], [], [Stage("S", ["s"])])

    class OneGroup(Presentation):
        def field(self, session, name):
            return FieldSpec(kind=CHECKBOX_LIST, label="options", group="G")

        def diagram(self, session, stage):
            return Diagram("Hub", (Node("G", "Group"),))

    adapter = Adapter(controller(spec, presentation=OneGroup()))

    def line_of(text):
        """Return the line of an option."""
        box = adapter.control("toggle", "s", text)
        return next(x for x in widgets_in(adapter.root)
                    if "pcp-check-line" in classes(x) and box in list(widgets_in(x)))

    adapter.control("toggle", "s", "a").value = True
    finalize = adapter.control("apply", "s")
    assert finalize.description == "Finalize selection (1)" and not finalize.disabled
    assert finalize in list(widgets_in(line_of("a")))
    adapter.control("toggle", "s", "c").value = True
    finalize = adapter.control("apply", "s")
    assert finalize.disabled and finalize in list(widgets_in(line_of("c")))
    assert any("Not a with c" in t for t in texts(line_of("c")))
    adapter.control("toggle", "s", "a").value = False
    finalize = adapter.control("apply", "s")
    assert finalize in list(widgets_in(line_of("c"))) and not finalize.disabled
    adapter.control("toggle", "s", "b").value = True
    adapter.control("toggle", "s", "b").value = False
    assert adapter.control("apply", "s") in list(widgets_in(line_of("c")))
    adapter.control("apply", "s").click()
    assert adapter.controller.session.configuration["s"] == frozenset({"c"})
