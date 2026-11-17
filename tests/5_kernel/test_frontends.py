"""Tests for the frontends of a session without a toolkit: the screen model, the controller,
the tools' runner, the startup phases, the log and the text adapter, on the small model of
tests.frontend_model.
"""

import dataclasses
import json
import logging
import sys
import threading
import time

import pytest
from z3 import And, Implies, Not, Or

from ProConPy.frontends.controller import ACCEPTED, ERROR, NONE, REFUSED, Controller, Intent
from ProConPy.frontends.log import Log
from ProConPy.frontends.screen import (CHECKBOX_LIST, MATRIX, NUMBER, OPTION_TABLE, PAGE, Apply,
                                       Field, Message, cell_name, matches)
from ProConPy.frontends.startup import Startup
from ProConPy.frontends.text import do, parse, render
from ProConPy.frontends.tools import (CANCELLED, DONE, FAILED, RUNNING, Cancelled,
                                      FunctionFailed, Tool, ToolResult, run_function)
from ProConPy.kernel.session import Session
from ProConPy.kernel.spec import Constraint, ExternalVar, Has, OneOfVar, SomeOfVar, Spec, Stage
from tests.frontend_model import (Command, ModelPresentation, card, changing_state, field, focus,
                                  model_spec, run)
from tests.frontend_model import controller as new_controller


def run_tool(controller, stage, action="run"):
    """Run an action of a stage's tool, wait for the run, and return the next screen."""
    _, outcome = controller.handle(Intent.run_tool(stage, action))
    assert outcome.kind == ACCEPTED, outcome
    return controller.wait_for_tool(stage, timeout=30)


#: A command that prints one line.
MADE = [sys.executable, "-c", "print('made')"]


def test_overview_and_summaries():
    """The overview lists the closed and active stages and the remaining top-level stages; a
    closed stage is a summary with Reopen; the custom branch has a heading; skipped stages do
    not appear."""
    controller = new_controller()
    screen = controller.screen()
    assert [(e.stage, e.state) for e in screen.overview] == [
        ("Kind", "active"), ("Domain", "upcoming"), ("Build", "upcoming"),
        ("Output", "upcoming")]
    screen = run(controller, "pick kind custom", "pick physics complex")
    assert [(e.stage, e.state, e.summary) for e in screen.overview[:3]] == [
        ("Kind", "closed", "custom"), ("Physics", "closed", "complex"),
        ("Extras", "active", "")]
    assert "Preset" not in [e.stage for e in screen.overview]
    physics = card(screen, "Physics")
    assert (physics.state, physics.summary, physics.headings) == (
        "closed", "complex", ("Custom model",))
    assert [b.name for b in physics.buttons] == ["reopen"]
    assert card(screen, "Extras").fields[0].kind == CHECKBOX_LIST
    lines = render(screen)
    assert "  Custom model" in lines
    assert lines[1].startswith("✓ Kind: custom  ✓ Physics: complex  ● Extras")


def test_option_table_search_and_paging():
    """A long list hides its unavailable options until asked, and shows a page until the user
    asks for all; the search keeps the options with any of its words, and all of its quoted
    words; descriptions are searched too."""
    controller = new_controller()
    screen = run(controller, "pick kind standard")
    preset = field(screen, "preset")
    assert (preset.kind, len(preset.options), preset.total, preset.unavailable) == (
        OPTION_TABLE, PAGE, 19, 1)
    assert preset.options[0].description == "preset number 1"
    screen = run(controller, "page preset")
    assert len(field(screen, "preset").options) == 19
    assert "p13" not in [o.text for o in field(screen, "preset").options]
    screen = run(controller, "unavailable preset")
    preset = field(screen, "preset")
    assert len(preset.options) == 20 and preset.show_unavailable
    screen = run(controller, "search preset 'p01 p02 p17'")
    assert [o.text for o in field(screen, "preset").options] == ["p01", "p02", "p17"]
    screen = run(controller, "search preset 'p1 \"number 17\"'")
    assert [o.text for o in field(screen, "preset").options] == ["p17"]
    screen = run(controller, "search preset '\"number 1\"'")
    assert [o.text for o in field(screen, "preset").options] == [
        "p01", "p10", "p11", "p12", "p13", "p14", "p15", "p16", "p17", "p18", "p19"]
    assert matches("p01 preset", "") and not matches("p01", '"p02"')
    # The searches computed no validity: the display is kept until the session changes
    assert {o.text: o.valid for o in field(screen, "preset").options}["p13"] is False


def test_validity_and_reason_on_request():
    """An invalid option is marked, its reason appears once asked, and picking it is refused
    with that reason at the field."""
    controller = new_controller()
    run(controller, "pick kind standard", "page preset", "unavailable preset")
    screen, outcome = controller.handle(Intent.explain("preset", "p13"))
    row = next(o for o in field(screen, "preset").options if o.text == "p13")
    assert row.valid is False and "Preset p13 is retired" in row.reason
    assert "~p13~" in "\n".join(render(screen))
    screen, outcome = controller.handle(Intent.pick("preset", "p13"))
    assert outcome.kind == REFUSED and "Preset p13 is retired" in outcome.message
    assert field(screen, "preset").message.text == outcome.message
    # The message stays until the next intent
    screen, _ = controller.handle(Intent.search("preset", ""))
    assert field(screen, "preset").message is None


def test_draft_of_a_checkbox_list():
    """Ticks go to a draft, which can be applied once the session accepts it, and which names
    the option ticked last of those still ticked; applying sets the value and drops the
    draft."""
    controller = new_controller()
    screen = run(controller, "pick kind custom", "pick physics simple", "toggle extras heat")
    extras = field(screen, "extras")
    assert extras.text == "" and [o.ticked for o in extras.options] == [True, False, False]
    assert extras.apply.ticked == 1 and extras.apply.changes == 1
    assert not extras.apply.allowed and "energy or mass" in extras.apply.reason
    screen = run(controller, "toggle extras mass")
    assert field(screen, "extras").apply == Apply(2, 2, True, last="mass")
    screen = run(controller, "toggle extras mass")
    assert field(screen, "extras").apply.last == "heat"
    screen = run(controller, "toggle extras mass", "apply extras")
    assert card(screen, "Extras").summary == "heat+mass"
    assert controller.session.configuration["extras"] == frozenset({"heat", "mass"})


def test_refused_text_keeps_the_value():
    """A refused text leaves the field's text at the value, so a widget shows the value again,
    and the message says what was refused; an implied number is a hint."""
    controller = new_controller()
    screen = run(controller, "pick kind custom", "pick physics simple", "toggle extras energy",
                 "apply extras", "pick extent whole")
    assert field(screen, "length").implied == "360.0"
    screen, outcome = controller.handle(Intent.set("length", "abc"))
    assert outcome.kind == REFUSED and field(screen, "length").text == ""
    assert "not a real number" in field(screen, "length").message.text
    screen, outcome = controller.handle(Intent.set("length", "100"))
    assert outcome.kind == REFUSED and "A whole domain is 360 long" in outcome.message
    screen = run(controller, "set length 360")
    assert field(screen, "length").text == "360.0" and field(screen, "length").implied == ""
    screen, outcome = controller.handle(Intent.set("name", "two words"))
    assert outcome.kind == REFUSED and field(screen, "name").text == ""


def finish_domain(controller):
    """Choose a custom model and its domain, and return the screen."""
    return run(controller, "pick kind custom", "pick physics simple", "toggle extras mass",
               "apply extras", "pick extent part", "set length 90", "set name trial")


def test_back_goes_to_the_finished_stage_before():
    """The active card's Back goes to the finished stage before it: at once if no choices
    would be lost, and else it shows that stage's card open, and a change there asks first;
    the closed card's button and the reopened stage's Continue have their labels."""
    controller = new_controller()
    screen = run(controller, "pick kind custom", "pick physics simple")
    extras = card(screen, "Extras")
    assert [(b.name, b.label) for b in extras.buttons] == [("back", "▲ Back")]
    assert [b.label for b in card(screen, "Physics").buttons] == ["Return here"]
    screen = run(controller, "button Extras back")
    # The reopened stage asks whether to go on with its values
    prompt = card(screen, "Physics").prompt
    assert controller.session.active == "Physics" and prompt.text == \
        "Keep these values and go on?"
    assert [(b.name, b.label, b.role) for b in prompt.buttons] == [("confirm", "Continue",
                                                                     "safe")]
    screen = run(controller, "button Physics confirm", "toggle extras mass", "apply extras",
                 "pick extent part")
    screen, outcome = controller.handle(Intent.button("Domain", "back"))
    assert outcome.kind == NONE and controller.session.active == "Domain"
    assert card(screen, "Extras").focus and card(screen, "Extras").prompt is None
    # A change that is not valid is refused without a question
    screen = run(controller, "toggle extras mass", "toggle extras heat", "!apply extras")
    assert card(screen, "Extras").prompt is None
    screen = run(controller, "toggle extras energy", "apply extras")
    prompt = card(screen, "Extras").prompt
    assert prompt.stage == "Extras" and prompt.text == (
        "Change extras to heat+energy? This clears your choices in 1 later stage: Domain.")
    run(controller, "button Extras change_confirmed")
    assert controller.session.configuration["extras"] == frozenset({"heat", "energy"})
    assert controller.session.active == "Domain"


def test_progress_and_just_closed_stages():
    """The active card counts the values set and the implied ones; when an intent closes a
    stage, its card is marked as just closed until the next intent. A stage the user
    completed needs no notice."""
    controller = new_controller()
    screen = run(controller, "pick kind custom", "pick physics simple", "toggle extras mass",
                 "apply extras")
    assert card(screen, "Extras").just_closed and not card(screen, "Physics").just_closed
    assert card(screen, "Domain").message is None
    assert card(screen, "Domain").progress == (0, 3, 0)
    screen = run(controller, "pick extent whole")
    assert card(screen, "Domain").progress == (1, 3, 1)
    assert not card(screen, "Extras").just_closed


@pytest.mark.parametrize("needs_a", [False, True])
def test_a_set_with_one_valid_option_is_implied_only_if_the_session_says_so(needs_a):
    """A set whose only valid option is a is not implied while the empty set is valid too;
    it is implied once a constraint requires a. The card counts it as implied only then."""
    s = SomeOfVar("s", ("a", "b"))
    constraints = [Constraint("no b", Not(Has(s, "b")), "No b.")]
    if needs_a:
        constraints.append(Constraint("needs a", Has(s, "a"), "Needs a."))
    spec = Spec([s], constraints, [], [Stage("A", ["s"])])
    screen = new_controller(spec).screen()
    assert field(screen, "s").implied == ("a" if needs_a else "")
    assert card(screen, "A").progress == (0, 1, 1 if needs_a else 0)


def test_the_marks_of_a_set_follow_its_ticks():
    """The marks of a checkbox list follow the ticks, which the session does not have: once
    x is applied, y, which excludes x, is crossed out, and with x unticked it is valid again.
    So does the reason for a mark, which names the ticks, and which an option shows only while
    the ticks stay. With nothing ticked, Apply is disabled with a hint, since that is a step
    between two choices; ticks that conflict are refused, with the set in words."""
    g = SomeOfVar("g", ("none", "x", "y"))
    spec = Spec([g, OneOfVar("h", ("u", "v"))], [
        Constraint("none or some", Has(g, "none") == Not(Or(Has(g, "x"), Has(g, "y"))),
                   "Choose none or at least one option, not both."),
        Constraint("x or y", Not(And(Has(g, "x"), Has(g, "y"))), "x and y exclude each other.")],
        [], [Stage("A", ["g", "h"])])
    controller = new_controller(spec)

    def marks(screen):
        return {r.text: r.valid for r in field(screen, "g").options}

    assert marks(run(controller, "toggle g x", "apply g")) == {
        "none": False, "x": True, "y": False}
    screen = run(controller, "toggle g x")
    assert marks(screen) == {"none": True, "x": True, "y": True}
    assert field(screen, "g").apply == Apply(0, 1, False, "Tick at least one option.", "",
                                             "info")
    screen = run(controller, "toggle g y")
    assert marks(screen) == {"none": False, "x": False, "y": True}
    assert field(screen, "g").apply.allowed
    reasons = {o: do(controller, f"explain g {o}")[1].message for o in ("x", "none")}
    assert reasons == {
        "x": "g cannot be x. It is excluded by: x and y exclude each other; g = y.",
        "none": "g cannot be none. It is excluded by: Choose none or at least one option, "
                "not both; g = y."}

    def reason(screen, text):
        return next(r.reason for r in field(screen, "g").options if r.text == text)

    assert reason(controller.screen(), "x") == reasons["x"]
    screen = run(controller, "toggle g x")
    assert reason(screen, "x") is None
    apply = field(screen, "g").apply
    assert not apply.allowed and apply.level == "error"
    assert apply.reason.startswith("g cannot be 'x' and 'y' together.")


def test_implied_values_are_shown_before_going_on():
    """When an intent closes a stage whose values the earlier choices implied, the screen
    stays on that stage: its card is open, with a prompt that names the values and continues,
    while the session has moved on. Continue opens the active card."""
    first, second = OneOfVar("first", ("x", "y")), OneOfVar("second", ("p", "q"))
    third = OneOfVar("third", ("u", "v"))
    spec = Spec([first, second, third],
                [Constraint("x needs p", Implies(first == "x", second == "p"), "x needs p.")],
                [], [Stage("A", ["first"]), Stage("B", ["second"], frozenset({"skip-if-implied"})),
                     Stage("C", ["third"])])
    controller = new_controller(spec)
    screen = run(controller, "pick first x")
    assert controller.session.active == "C"
    assert card(screen, "A").just_closed and card(screen, "B").just_closed
    assert focus(screen).stage == "B"
    prompt = card(screen, "B").prompt
    assert prompt.level == "info" and prompt.text == \
        "Your choices imply the remaining values of B: second = p."
    assert [(b.name, b.label, b.role) for b in prompt.buttons] == [("continue", "Continue",
                                                                     "safe")]
    assert [b.label for b in card(screen, "C").buttons] == ["Return here"]
    screen = run(controller, "button B continue")
    assert focus(screen).stage == "C"
    # A stage the user completed goes on at once; once all are closed, the last card stays
    # open and asks whether to start over, which clears all choices
    screen = run(controller, "pick third u")
    assert controller.session.active is None and focus(screen).stage == "C"
    prompt = card(screen, "C").prompt
    assert [(b.name, b.role) for b in prompt.buttons] == [("start_over", "danger")]
    screen = run(controller, "button C start_over")
    assert controller.session.active == "A" and controller.session.choices == {}
    assert focus(screen).stage == "A"


def test_a_short_list_shows_its_unavailable_options():
    """A checkbox list of a page or less shows its options that are not valid, muted, so it
    counts none as hidden; a long list hides them and counts them."""
    short = SomeOfVar("short", ("a", "b", "c"), separator="+")
    spec = Spec([short], [Constraint("no c", Not(Has(short, "c")), "No c.")], [],
                [Stage("S", ["short"])])
    listed = field(new_controller(spec).screen(), "short")
    assert [(o.text, o.valid) for o in listed.options] == [("a", True), ("b", True),
                                                           ("c", False)]
    assert listed.unavailable == 0 and listed.total == 3


def test_hidden_options_are_not_shown_unless_chosen():
    """Options that the presentation hides are not shown, unless one is the value."""
    class Hiding(ModelPresentation):
        def hidden(self, session, name):
            return frozenset({"p01", "p02"}) if name == "preset" else frozenset()

    controller = new_controller(presentation=Hiding())
    screen = run(controller, "pick kind standard", "page preset")
    assert [o.text for o in field(screen, "preset").options][:2] == ["p03", "p04"]


def test_returning_to_a_stage_asks_only_before_a_change():
    """Returning to a stage whose reopening would clear later choices shows its card open,
    with its values, and folds the active card; the session stays as it is. A change there
    asks first, naming the stages it clears; Cancel keeps everything, and the change asked
    for reopens the stage and is made. With no later choices, returning reopens at once."""
    controller = new_controller()
    finish_domain(controller)
    screen, outcome = controller.handle(Intent.button("Physics", "reopen"))
    physics, build = card(screen, "Physics"), card(screen, "Build")
    assert outcome.kind == NONE and controller.session.active == "Build"
    assert focus(screen).stage == "Physics"
    assert physics.state == "closed" and physics.prompt is None
    assert [(f.name, f.text, f.editable) for f in physics.fields] == [("physics", "simple",
                                                                       True)]
    assert build.state == "active" and not build.fields and build.tool is None
    assert [b.label for b in build.buttons] == ["Return here"]
    # The value it has asks nothing
    screen, outcome = controller.handle(Intent.pick("physics", "simple"))
    assert outcome.kind == NONE and card(screen, "Physics").prompt is None
    screen, outcome = controller.handle(Intent.pick("physics", "complex"))
    prompt = card(screen, "Physics").prompt
    assert outcome.kind == NONE and prompt.text == (
        "Change physics to complex? This clears your choices in 2 later stages: Extras, "
        "Domain.")
    assert prompt.level == "danger"
    assert [(b.name, b.label, b.role) for b in prompt.buttons] == [
        ("change_confirmed", "Change", "danger"), ("cancel", "Cancel", "safe")]
    assert field(screen, "physics").message.level == "info"
    screen = run(controller, "button Physics cancel")
    assert card(screen, "Physics").focus and card(screen, "Physics").prompt is None
    assert field(screen, "physics").message is None
    assert controller.session.configuration["physics"] == "simple"
    # Return here on the current step folds the finished stage again
    assert focus(run(controller, "button Build reopen")).stage == "Build"
    screen = run(controller, "button Physics reopen", "pick physics complex",
                 "button Physics change_confirmed")
    assert controller.session.configuration["physics"] == "complex"
    assert controller.session.active == "Extras" and "extras" not in controller.session.choices
    assert focus(screen).stage == "Extras"
    screen, outcome = controller.handle(Intent.button("Physics", "reopen"))
    assert outcome.kind == ACCEPTED and controller.session.active == "Physics"


def test_clear_in_a_finished_stage_asks_first():
    """Clear in the card of a finished stage the user returned to asks first, and then
    clears that stage and the later ones."""
    controller = new_controller()
    finish_domain(controller)
    screen = run(controller, "button Physics reopen", "button Physics revert")
    assert card(screen, "Physics").prompt.text.startswith("Clear the choices of Physics? ")
    run(controller, "button Physics change_confirmed")
    assert controller.session.active == "Physics"
    assert not {"physics", "extras", "extent"} & set(controller.session.choices)


def test_a_field_offers_the_presentations_suggestion():
    """A field without a value shows the value the presentation suggests, which is not set
    until the user takes it; with a value, the field has no suggestion."""
    controller = new_controller(tools={"Build": Command([sys.executable, "-c",
                                                          "print('built')"])})
    finish_domain(controller)
    run_tool(controller, "Build")
    screen = run(controller, "confirm Build")
    assert controller.session.active == "Output"
    assert "folder" not in controller.session.configuration
    assert field(screen, "folder").suggested == "/runs/trial"
    assert any("suggested: /runs/trial" in line for line in render(screen))
    screen = run(controller, "set folder /runs/trial")
    assert controller.session.configuration["folder"] == "/runs/trial"


def test_a_tool_runs_and_its_output_stays():
    """A tool's output arrives in its panel. The stage's prompt says what is left before it
    can be confirmed, and its Confirm, enabled, checks again: refused, the prompt is red;
    after a successful run, it closes the stage. The output stays in the panel."""
    tool = Command([sys.executable, "-c", "print('one'); print('two')"])
    controller = new_controller(tools={"Build": tool})
    screen = finish_domain(controller)
    panel, prompt = card(screen, "Build").tool, card(screen, "Build").prompt
    assert panel.state == "idle"
    assert "confirm" not in [b.name for b in card(screen, "Build").buttons]
    assert prompt.text == "Run Command first. Then confirm." and prompt.level == "info"
    assert [(b.name, b.enabled, b.role) for b in prompt.buttons] == [("confirm", True, "safe")]
    screen, outcome = controller.handle(Intent.button("Build", "confirm"))
    assert outcome.kind == REFUSED and card(screen, "Build").prompt.level == "danger"
    build = card(run_tool(controller, "Build"), "Build")
    assert (build.tool.state, build.tool.log, build.tool.result) == (
        DONE, ("one", "two"), "exit code 0")
    assert build.prompt.text == "Confirm to go on."
    screen = run(controller, "confirm Build", "set folder /runs/trial")
    assert card(screen, "Build").state == "closed"
    # Returned to, the finished stage shows its panel, and asks nothing until a change; a
    # run there asks first
    build = card(run(controller, "button Build reopen"), "Build")
    assert build.tool.log == ("one", "two") and build.prompt is None
    assert not any(f.editable for f in build.tool.fields)
    screen, outcome = controller.handle(Intent.run_tool("Build", "run"))
    prompt = card(screen, "Build").prompt
    assert outcome.kind == NONE and controller.run_of("Build").state == DONE
    assert [b.label for b in prompt.buttons] == ["Run", "Cancel"]
    run(controller, "button Build change_confirmed")
    assert controller.session.active == "Build" and controller.run_of("Build").state in (
        RUNNING, DONE)
    controller.wait_for_tool("Build", timeout=30)


def test_a_stage_its_tool_confirms_stays_open_with_the_result():
    """When a successful run confirms its stage, e.g., a run that completes the stage's work,
    the stage's card stays open with the run's output and result, so the user sees them. Once
    all stages are closed, the panel has no actions, and Start over clears the choices and the
    runs."""
    controller = new_controller(tools={"Build": Command(MADE, confirms=("run",))})
    finish_domain(controller)
    build = card(run_tool(controller, "Build"), "Build")
    assert controller.session.status("Build") == "closed"
    assert build.focus and build.tool.log == ("made",) and build.tool.result == "exit code 0"
    # With the tool's stage last, as a launch is, all stages are closed: nothing runs, and
    # the card asks whether to start over
    first = OneOfVar("first", ("x", "y"))
    spec = Spec([first], [], [], [Stage("A", ["first"]),
                                  Stage("Build", [], frozenset({"require-confirm"}))])
    controller = new_controller(spec, tools={"Build": Command(MADE, (), ("run",))})
    run(controller, "pick first x")
    build = card(run_tool(controller, "Build"), "Build")
    assert controller.session.active is None and build.focus and build.tool.actions == ()
    assert [b.name for b in build.prompt.buttons] == ["start_over"]
    run(controller, "button Build start_over")
    assert controller.session.active == "A" and controller.session.choices == {}
    assert controller.run_of("Build") is None


def test_once_complete_an_earlier_stage_can_be_changed():
    """Once all stages are complete, the prompt of the last card offers Start over and says
    that returning to an earlier stage allows changes. Returning to a stage only shows its
    card open, without that prompt, and returning to the last one does not reopen it. A
    change asks first, naming the last stage as confirmed, and then reopens the stage; the
    run that confirmed the last stage is no longer shown, since its work is not this
    configuration's."""
    first, second = OneOfVar("first", ("x", "y")), OneOfVar("second", ("p", "q"))
    spec = Spec([first, second], [], [], [
        Stage("A", ["first"]), Stage("B", ["second"]),
        Stage("Build", [], frozenset({"require-confirm"}))])
    controller = new_controller(spec, tools={"Build": Command(MADE, (), ("run",))})
    run(controller, "pick first x", "pick second p")
    build = card(run_tool(controller, "Build"), "Build")
    assert controller.session.active is None and build.focus
    assert build.prompt.text.startswith("All stages are complete. Start over clears all")
    assert "return to an earlier stage" in build.prompt.text
    screen = run(controller, "button B reopen")
    assert focus(screen).stage == "B" and card(screen, "B").prompt is None
    assert [(f.name, f.editable) for f in card(screen, "B").fields] == [("second", True)]
    screen = run(controller, "button Build reopen")
    assert controller.session.active is None
    assert [b.name for b in card(screen, "Build").prompt.buttons] == ["start_over"]
    screen = run(controller, "button A reopen", "pick first y")
    assert card(screen, "A").prompt.text.endswith(": B, Build (confirmed).")
    screen = run(controller, "button A change_confirmed")
    assert controller.session.configuration["first"] == "y"
    assert controller.session.active == "B" and "second" not in controller.session.choices
    assert controller.run_of("Build") is None and controller.tools["Build"].result is None


def sleepy(seconds):
    """Print a line, sleep and return the seconds; run_function calls it in a new process."""
    print("sleeping", flush=True)
    time.sleep(seconds)
    return seconds


def test_a_function_runs_in_a_new_process():
    """run_function returns what the function returns and gives each line it prints to log.
    An exception gives its last line of output; Cancel terminates the process."""
    lines, cancel = [], threading.Event()
    assert run_function(f"{__name__}:sleepy", {"seconds": 0}, lines.append, cancel) == 0
    assert lines == ["sleeping"]
    with pytest.raises(FunctionFailed, match="JSONDecodeError"):
        run_function("json:loads", {"s": "not json"}, lines.append, cancel)
    assert any(line.startswith("Traceback") for line in lines)
    outcome = []

    def call():
        try:
            run_function(f"{__name__}:sleepy", {"seconds": 60}, outcome.append, cancel)
        except Cancelled:
            outcome.append("cancelled")

    thread = threading.Thread(target=call)
    started = time.perf_counter()
    thread.start()
    while "sleeping" not in outcome and time.perf_counter() - started < 30:
        time.sleep(0.1)
    cancel.set()
    thread.join(30)
    assert outcome == ["sleeping", "cancelled"] and time.perf_counter() - started < 30


def test_a_stage_with_typed_values_ends_with_continue():
    """A stage with a text or number field ends with Continue, something to click once the
    values are typed, since a typed value reaches the session when its box loses the focus.
    A click with values missing turns the prompt red, and the prompt names them; a click that
    arrives after the last value closed the stage does nothing."""
    controller = new_controller()
    screen = run(controller, "pick kind custom", "pick physics simple", "toggle extras mass",
                 "apply extras")
    prompt = card(screen, "Domain").prompt
    assert prompt.text == "Fill in the values above, then continue." and prompt.level == "info"
    assert [(b.name, b.enabled, b.role) for b in prompt.buttons] == [("continue", True, "safe")]
    screen, outcome = controller.handle(Intent.button("Domain", "continue"))
    domain = card(screen, "Domain")
    assert outcome.kind == REFUSED and domain.prompt.level == "danger"
    # The red prompt says why, so the card has no second message
    assert domain.prompt.text.startswith("Set ") and domain.message is None
    run(controller, "pick extent part", "set length 90", "set name trial")
    assert controller.session.status("Domain") == "closed"
    screen, outcome = controller.handle(Intent.button("Domain", "continue"))
    assert outcome.kind == NONE and controller.session.active == "Build"


def test_a_card_asks_for_attention_with_one_thing_at_a_time():
    """While a field shows the refusal of the last intent, the stage's own question waits; it
    comes back with the next intent."""
    controller = new_controller()
    screen = run(controller, "pick kind custom", "pick physics simple", "toggle extras mass",
                 "apply extras", "!set length 'not a number'")
    assert field(screen, "length").message.level == "error"
    assert card(screen, "Domain").prompt is None
    screen = run(controller, "pick extent part")
    assert card(screen, "Domain").prompt.text == "Fill in the values above, then continue."


def test_an_action_with_a_missing_input_stays_enabled():
    """A tool's action stays enabled while one of its inputs has no value, since a value typed
    last reaches the session when its text box loses the focus, just before the click. A
    click while the input is missing names it by its label; once it is set, the click runs."""
    name = ExternalVar("run", label="Name of the run")
    spec = Spec([name], [], [], [Stage("Make", ["run"], frozenset({"require-confirm"}))])
    controller = new_controller(spec, tools={"Make": Command(MADE, inputs=("run",))})
    action = card(controller.screen(), "Make").tool.actions[0]
    assert action.enabled and action.hint == "Set Name of the run first."
    screen = run(controller, "!run Make run")
    assert card(screen, "Make").message == Message(
        "warning", "Set Name of the run before running Command.")
    run(controller, "set run trial1")
    assert run_tool(controller, "Make").cards[0].tool.log == ("made",)


def test_a_tool_does_not_block_other_intents():
    """While a tool sleeps, an intent in another stage is handled at once; reopening an
    earlier stage cancels the run."""
    sleeper = Command([sys.executable, "-c", "import time; time.sleep(3)"])
    controller = new_controller(tools={"Build": sleeper})
    finish_domain(controller)
    controller.handle(Intent.run_tool("Build", "run"))
    run_ = controller.run_of("Build")
    assert run_.state == RUNNING
    started = time.perf_counter()
    screen, outcome = controller.handle(Intent.button("Domain", "reopen"))
    assert outcome.kind == ACCEPTED and time.perf_counter() - started < 1.0
    assert run_.wait(timeout=10) and run_.state == CANCELLED
    assert controller.run_of("Build") is None and controller.session.active == "Domain"


def test_a_tool_that_raises_leaves_its_result_in_the_panel():
    """An exception in a tool is the panel's failed result, with the traceback."""
    class Broken(Tool):
        def run(self, action, config, log, cancel):
            log("starting")
            raise RuntimeError("the input file is unreadable")

    controller = new_controller(tools={"Build": Broken("broken", "Broken")})
    finish_domain(controller)
    build = card(run_tool(controller, "Build"), "Build")
    assert build.tool.state == FAILED and build.tool.log == ("starting",)
    assert "the input file is unreadable" in build.tool.result
    assert "RuntimeError" in build.tool.details
    assert build.prompt.text == "The last run of Broken failed. Run it again. Then confirm."


def test_an_intent_that_raises_leaves_a_message():
    """An exception in an intent is a message in the stage card with the traceback, and the
    next intent works."""
    class Fragile(Tool):
        def fields(self, config):
            return (Field(name="speed", kind=NUMBER, label="speed"),)

        def set_field(self, name, text):
            raise ZeroDivisionError("division by zero")

    controller = new_controller(tools={"Build": Fragile("fragile", "Fragile")})
    finish_domain(controller)
    screen, outcome = controller.handle(Intent.set("speed", "1"))
    message = card(screen, "Build").message
    assert outcome.kind == ERROR and message.level == "error"
    assert message.text.startswith("Internal error: ZeroDivisionError")
    assert "Traceback" in message.details
    screen, outcome = controller.handle(Intent.button("Domain", "reopen"))
    assert outcome.kind == ACCEPTED and controller.session.active == "Domain"


class Table(Tool):
    """A tool with a matrix field M of two rows and two columns of whole numbers."""

    def __init__(self):
        super().__init__("table", "Table")
        self.cells, self.calls = {"r1": ["0", "0"], "r2": ["0", "0"]}, []

    def fields(self, config):
        return (Field(name="M", kind=MATRIX, label="Values", rows=("r1", "r2"),
                      columns=("a", "b"),
                      cells=tuple(tuple(self.cells[row]) for row in ("r1", "r2"))),)

    def set_field(self, name, text):
        self.calls.append((name, text))
        if not text.isdigit():
            return f"A value must be a whole number, not {text!r}."
        _, row, column = name.split("/")
        self.cells[row][int(column) - 1] = text
        return None


def table_controller():
    """Return a controller whose one stage, Make, has the Table tool."""
    spec = Spec([OneOfVar("x", ("a", "b"))], [], [], [Stage("Make", ["x"])])
    return new_controller(spec, tools={"Make": Table()})


def test_a_cell_of_a_tools_matrix_is_set_by_its_name():
    """A cell of a tool's matrix field has a name of its own, the field's name, the row's
    name and the column's number from 1, by which set reaches the tool's set_field; the
    text adapter shows the new value in its row."""
    controller = table_controller()
    assert cell_name("M", "r1", 2) == "M/r1/2"
    lines = render(run(controller, "set M/r1/2 4"))
    assert controller.tools["Make"].calls == [("M/r1/2", "4")]
    assert any(line.endswith("r1: 0 4") for line in lines)


def test_a_changed_field_of_a_tool_asks_for_a_new_run():
    """After a successful run, a changed value of the tool's own fields, e.g., a cell of its
    matrix, asks for a new run before the stage can be confirmed, as a changed input does.
    While the tool runs, its fields cannot be set, so the run's result holds for the values
    that the fields have when it ends."""
    gate = threading.Event()

    class Filler(Table):
        def run(self, action, config, log, cancel):
            gate.wait(10)
            return ToolResult(True, "filled")

    spec = Spec([OneOfVar("x", ("a", "b"))], [], [], [Stage("Make", ["x"])])
    controller = new_controller(spec, tools={"Make": Filler()})
    run(controller, "pick x a", "run Make run")
    screen, outcome = controller.handle(Intent.set("M/r1/1", "3"))
    assert outcome.kind == REFUSED and outcome.message == "Wait until Table finishes."
    gate.set()
    controller.wait_for_tool("Make", timeout=30)
    assert controller.tools["Make"].confirmable(controller.config) == (True, "")
    run(controller, "set M/r1/1 3")
    assert controller.tools["Make"].confirmable(controller.config) == (
        False, "The inputs changed since Table ran. Run it again.")
    screen, outcome = controller.handle(Intent.button("Make", "confirm"))
    assert outcome.kind == REFUSED and controller.session.active == "Make"


def test_a_refused_cell_shows_its_message_at_the_matrix():
    """A text that the tool refuses for a cell of its matrix is shown at the matrix field,
    since the cell has no field of its own."""
    controller = table_controller()
    screen = run(controller, "!set M/r2/1 abc")
    matrix = card(screen, "Make").tool.fields[0]
    assert matrix.message == Message("error", "A value must be a whole number, not 'abc'.")
    assert matrix.cells == (("0", "0"), ("0", "0"))
    screen = run(controller, "set M/r2/1 7")
    assert card(screen, "Make").tool.fields[0].message is None


def test_a_refused_field_of_a_tool_holds_the_stages_question():
    """A refusal at a field of a tool's panel is the one thing the card asks about: the
    stage's Confirm waits until the next intent, as it does for a refusal at a variable's
    field."""
    class Speed(Tool):
        def __init__(self):
            super().__init__("speed", "Speed")
            self.speed = ""

        def fields(self, config):
            return (Field(name="speed", kind=NUMBER, label="speed", text=self.speed),)

        def set_field(self, name, text):
            if not text.isdigit():
                return f"The speed must be a whole number, not {text!r}."
            self.speed = text
            return None

    controller = new_controller(tools={"Build": Speed()})
    screen = finish_domain(controller)
    assert [b.name for b in card(screen, "Build").prompt.buttons] == ["confirm"]
    build = card(run(controller, "!set speed fast"), "Build")
    assert build.tool.fields[0].message.level == "error" and build.prompt is None
    build = card(run(controller, "set speed 3"), "Build")
    assert [b.name for b in build.prompt.buttons] == ["confirm"]


def test_a_startup_phase_that_raises_is_shown():
    """The startup panel shows the phases with their times, and the phase that failed with
    its message; the intents that need a session are refused."""
    def broken(results):
        raise FileNotFoundError(2, "No such file or directory", "/data/catalog.json")

    startup = Startup([("read", lambda results: results.update(n=1)), ("build", broken),
                       ("check", lambda results: None)])
    controller = Controller(startup=startup, title="Model")
    assert controller.screen().phase == "welcome"
    screen, outcome = controller.handle(Intent.start())
    assert outcome.kind == ERROR and screen.phase == "failed"
    assert [(p.name, p.state) for p in screen.startup.phases] == [
        ("read", "done"), ("build", "failed"), ("check", "waiting")]
    assert screen.startup.failed == "build" and "catalog.json" in screen.startup.message
    assert "FileNotFoundError" in screen.startup.details
    assert "! build failed" in "\n".join(render(screen))
    _, outcome = controller.handle(Intent.pick("kind", "custom"))
    assert outcome.kind == REFUSED


def test_a_startup_makes_the_session():
    """The phases run in order, each shown as it runs, and the last makes the session."""
    shown = []
    startup = Startup([("spec", lambda r: r.update(spec=model_spec())),
                       ("session", lambda r: r.update(session=Session(r["spec"]))),
                       ("screen", lambda r: r.update(presentation=ModelPresentation()))])
    controller = Controller(startup=startup)
    controller.on_change = lambda screen: shown.append(
        [p.state for p in screen.startup.phases])
    screen, outcome = controller.handle(Intent.start())
    assert outcome.kind == ACCEPTED and screen.phase == "ready"
    assert shown[0] == ["running", "waiting", "waiting"]
    assert shown[-1] == ["done", "done", "done"]
    assert all(p.seconds is not None for p in screen.startup.phases)


def test_the_log_leaves_the_root_logger_alone():
    """The log keeps the records of its loggers while attached, at its level, and the
    warnings of another logger at that logger's level. The root logger's handlers see none of
    them, e.g., a notebook's console. The root logger's handlers and level stay as they are,
    and the loggers are put back as they were."""
    class Kept(logging.Handler):
        def __init__(self):
            super().__init__()
            self.messages = []

        def emit(self, record):
            self.messages.append(record.getMessage())

    root, console = logging.getLogger(), Kept()
    root.addHandler(console)
    library = logging.getLogger("library")
    library_level = library.level
    # The library's own level, whatever the root's level is, e.g., after a module that runs
    # basicConfig was imported
    library.setLevel(logging.WARNING)
    try:
        loggers = [logging.getLogger(n) for n in ("ProConPy", "library")]
        before = (list(root.handlers), root.level,
                  [(lg.level, lg.propagate) for lg in loggers])
        log = Log(("ProConPy",), level="INFO", also=("library",))
        log.attach()
        logging.getLogger("ProConPy.kernel.example").info("a record")
        logging.getLogger("ProConPy.kernel.example").warning("a warning")
        logging.getLogger("library.part").info("not kept: below the library's level")
        logging.getLogger("library.part").warning("a library warning")
        logging.getLogger("elsewhere").warning("not kept")
        log.detach()
        logging.getLogger("ProConPy.kernel.example").warning("after closing")
        assert [r.message for r in log.records] == ["a record", "a warning",
                                                    "a library warning"]
        assert console.messages == ["not kept", "after closing"]
        assert (log.warnings, log.errors) == (2, 0)
        assert (list(root.handlers), root.level,
                [(lg.level, lg.propagate) for lg in loggers]) == before
        log.mark_read()
        assert log.warnings == 0 and "a warning" in log.text()
    finally:
        root.removeHandler(console)
        library.setLevel(library_level)


@pytest.mark.parametrize("order", ["first in, first out", "last in, first out"])
def test_two_logs_share_a_logger(order):
    """Two logs can hold the same logger, e.g., of two frontends after a notebook cell ran
    again. While both are attached, each keeps the records at its own level. Whichever is
    removed first, the other still keeps its records, and once both are removed the logger is
    as it was before the first."""
    logger = logging.getLogger("ProConPy.kernel.example")
    parent = logging.getLogger("ProConPy")
    before = (parent.level, parent.propagate)
    a, b = Log(("ProConPy",), level="DEBUG"), Log(("ProConPy",), level="WARNING")
    a.attach()
    b.attach()
    try:
        logger.debug("debug")
        logger.warning("warning")
        assert [r.message for r in a.records] == ["debug", "warning"]
        assert [r.message for r in b.records] == ["warning"]
        first, second = (a, b) if order == "first in, first out" else (b, a)
        first.detach()
        logger.warning("one log left")
        assert second.records[-1].message == "one log left"
        assert parent.propagate is False
        second.detach()
        assert (parent.level, parent.propagate) == before
    finally:
        a.detach()
        b.detach()


def test_each_outcome_is_shown_without_the_status_line():
    """A frontend need not show the status line. A refusal that no field or prompt shows,
    e.g., of a click on a button of a stage that is no longer active, is a warning in the
    card with the focus; the message of an accepted transition, e.g., that a default was not
    applied, is in its stage's card. show("log") shows the help, which has the log, and a
    screen that cannot be built is the help, with the error in the log."""
    first, second = OneOfVar("first", ("x", "y")), OneOfVar("second", ("p", "q"), default="q")
    spec = Spec([first, second],
                [Constraint("x needs p", Implies(first == "x", second == "p"), "x needs p.")],
                [], [Stage("A", ["first"]), Stage("B", ["second"])])
    log = Log(("ProConPy",), level="INFO")
    log.attach()
    try:
        controller = new_controller(spec, log=log, help_text="Hi.")
        run(controller, "pick first x")
        screen, outcome = controller.handle(Intent.button("B", "apply_defaults"))
        assert outcome.kind == ACCEPTED and "second" not in controller.session.configuration
        message = card(screen, "B").message
        assert message.level == "info" and message.text.startswith("Defaults not applied")
        screen, outcome = controller.handle(Intent.run_tool("A", "run"))
        assert outcome.kind == REFUSED
        assert card(screen, "B").message == Message("warning", "Stage 'A' has no tool.")
        screen, _ = controller.handle(Intent.show("log"))
        assert screen.view == "help" and screen.help == "Hi." and screen.log == log.records

        def broken():
            raise RuntimeError("no screen")

        controller._stages = broken
        screen, outcome = controller.handle(Intent.show("main"))
        assert outcome.kind == ERROR and screen.view == "help"
        assert "no screen" in screen.log[-1].message
    finally:
        log.detach()


def test_the_screen_is_plain_data():
    """A screen can be written as JSON, a checkbox list with ticks included, and two screens
    of the same state are equal."""
    controller = new_controller()
    run(controller, "pick kind custom", "pick physics simple", "toggle extras heat")
    screen = controller.screen()
    text = json.dumps(dataclasses.asdict(screen))
    assert '"stage": "Physics"' in text and '"ticked": true' in text
    assert screen == controller.screen()


def test_lines_of_text_name_intents():
    """Each intent has a line of text, and a wrong line says which intents there are."""
    assert parse("set name 'two words'") == Intent.set("name", "two words")
    assert parse("search preset") == Intent.search("preset", "")
    assert parse("run Build run") == Intent.run_tool("Build", "run")
    assert parse("confirm Build") == Intent.button("Build", "confirm")
    assert parse("level DEBUG") == Intent.log_level("DEBUG")
    with pytest.raises(ValueError, match="The intents are"):
        parse("jump Kind")
    with pytest.raises(ValueError, match="takes 2 arguments"):
        parse("pick kind")
    lines, outcome = do(new_controller(), "pick kind standard")
    assert outcome.kind == ACCEPTED and lines[0].startswith("Model")


#: The modules of the layer that import no toolkit.
LAYER = ("controller", "log", "screen", "startup", "text", "theme", "tools")


@pytest.mark.parametrize("name", LAYER)
def test_the_layer_keeps_no_module_or_class_state(name):
    """No module of the layer and no class in it holds a value that can change."""
    assert changing_state(f"ProConPy.frontends.{name}") == []


def test_a_preset_clears_the_stage_and_picks_its_values():
    """A preset of the active stage clears its choices and picks the preset's values in
    order; a refused value stops it, with the values before it set. A preset that closes its
    stage keeps the card open, asking the user to continue. A preset of a stage that is not
    the current step is refused."""
    from tests.frontend_model import TrioPresentation, trio_spec
    controller = new_controller(trio_spec(), presentation=TrioPresentation())
    assert [p.name for p in focus(controller.screen()).presets] == ["live", "clash"]
    run(controller, "pick a y", "pick b q")
    assert do(controller, "preset Trio live")[1].kind == ACCEPTED
    assert controller.session.configuration == {"a": "x", "b": "p", "c": "m"}
    prompt = focus(controller.screen()).prompt
    assert prompt.text == "Started from All live. Check the values, then continue."
    assert [b.name for b in prompt.buttons] == ["continue"]
    prompt = focus(run(controller, "button Trio continue")).prompt
    assert [b.name for b in prompt.buttons] == ["start_over"]
    run(controller, "button Trio revert")
    outcome = do(controller, "preset Trio clash")[1]
    assert outcome.kind == REFUSED and "x needs p" in outcome.message
    assert controller.session.configuration == {"a": "x"}
    assert do(controller, "preset Elsewhere live")[1].kind == REFUSED


def test_an_intent_that_chooses_several_values_keeps_the_card_open():
    """An intent that closes its stage by choosing several of its values at once, e.g., Apply
    defaults, keeps the stage's card open until the user continues, so the user sees the
    values. A pick that closes a stage goes on at once."""
    spec = Spec([OneOfVar("first", ("x", "y"), default="x"),
                 OneOfVar("second", ("p", "q"), default="q"), OneOfVar("third", ("m", "n")),
                 OneOfVar("fourth", ("u", "v"))],
                [], [], [Stage("A", ["first", "second"]), Stage("B", ["third"]),
                         Stage("C", ["fourth"])])
    controller = new_controller(spec)
    screen = run(controller, "button A apply_defaults")
    assert controller.session.status("A") == "closed" and focus(screen).stage == "A"
    assert focus(screen).prompt.text.endswith("Check the values, then continue.")
    assert focus(run(controller, "button A continue")).stage == "B"
    screen = run(controller, "pick third m")
    assert focus(screen).stage == "C" and focus(screen).prompt is None


def test_a_diagram_that_leaves_out_a_group_or_category_is_refused():
    """A diagram is refused when the screen is built, for any frontend, if a group of its
    stage's fields has no node, whose fields would be out of reach, or if a node's category
    is not among the categories. A category's link must be one that a frontend draws."""
    from ProConPy.frontends.screen import Category
    from tests.frontend_model import TrioPresentation, trio_spec

    class Partial(TrioPresentation):
        def diagram(self, session, stage):
            whole = super().diagram(session, stage)
            return dataclasses.replace(whole, nodes=whole.nodes[1:])

    class Unknown(TrioPresentation):
        def diagram(self, session, stage):
            whole = super().diagram(session, stage)
            node = dataclasses.replace(whole.nodes[0], category="zzz")
            return dataclasses.replace(whole, nodes=(node,) + whole.nodes[1:])

    with pytest.raises(ValueError, match=r"diagram of 'Trio' has no node for the groups \['A'\]"):
        new_controller(trio_spec(), presentation=Partial()).screen()
    with pytest.raises(ValueError, match=r"categories \['zzz'\], which are not among"):
        new_controller(trio_spec(), presentation=Unknown()).screen()
    with pytest.raises(ValueError, match="link 'inn'"):
        Category("live", "Live", link="inn")


def test_a_card_of_groups_shows_one_group_and_leads_to_the_next():
    """A card whose fields all have groups shows one group: at first the first group that
    needs a value; then the group the user chose, while its values stay as they were; once
    they change, the next group that needs a value, one with an implied value last, since the
    user still sets it. A group that the card does not have is refused."""
    from tests.frontend_model import TrioPresentation, trio_spec
    controller = new_controller(trio_spec(), presentation=TrioPresentation())
    assert focus(controller.screen()).group == "A"
    screen, outcome = controller.handle(Intent.show_group("Trio", "C"))
    assert outcome.kind == NONE and focus(screen).group == "C"
    run(controller, "group Trio A", "pick a y")
    assert focus(controller.screen()).group == "B"
    run(controller, "pick b q")
    # c's only valid value, n, is implied, and the user sets it
    assert focus(controller.screen()).group == "C"
    assert do(controller, "group Trio D")[1].kind == REFUSED


def test_a_node_shows_only_the_configuration():
    """A node of a diagram shows only what the presentation gives it from the configuration:
    a group whose value is implied but not set has no value in its node, while its field says
    that the value is implied, as the session reports it."""
    from tests.frontend_model import TrioPresentation, trio_spec
    controller = new_controller(trio_spec(), presentation=TrioPresentation())
    run(controller, "pick b q")
    screen = controller.screen()
    nodes = {n.group: n for n in focus(screen).diagram.nodes}
    assert (nodes["B"].value, nodes["B"].category) == ("q", "fake")
    assert nodes["C"].value == "" and nodes["A"].value == ""
    assert field(screen, "c").implied == "n" and field(screen, "a").implied == "y"
    assert controller.session.views["c"].implied == "n"
    assert "┃ Start from: [All live] [A clash]" in render(controller.screen())
