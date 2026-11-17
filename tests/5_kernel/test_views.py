"""Tests for the views: values from text and back, a script, what each stage status shows, the
buttons of a stage, reopening a stage to change a value, drafts of a SomeOfVar, observers,
equality of views, frontends (plain data, a terminal frontend, refusals and their reasons), and
the displays after random changes."""

import dataclasses
import json
import random
import warnings
import weakref

import pytest
from z3 import And, Implies, Not, Or

from ProConPy.kernel.engine import Engine
from ProConPy.kernel.session import INVALID, NOT_A_VALUE, NOT_ACTIVE, NOT_WAITING, UNDECIDED
from ProConPy.kernel.spec import (Constraint, ExternalVar, Has, NumericVar, OneOfVar, SomeOfVar,
                                  Spec, SpecError, Stage, When)
from ProConPy.kernel.views import Display, Option, Refused, StageDisplay, describe

from test_session import candidates, random_session_spec, start


def one_stage(variable):
    """Return a session with one variable in a stage that waits for a confirmation, so that
    the variable can be set again and again."""
    return start(Spec([variable], [], [], [Stage("Main", [variable.name], "require-confirm")]))


def model_spec():
    """A mode, a level asked only in detailed mode, physics, and tiles that need cores."""
    mode = OneOfVar("mode", ("simple", "detailed"))
    level = OneOfVar("level", ("low", "high"))
    physics = OneOfVar("physics", ("simple", "complex"))
    tiles, cores = OneOfVar("tiles", (1, 2, 4)), NumericVar("cores", "int", 1, 8)
    constraints = [
        Constraint("simple is low", Implies(mode == "simple", level == "low"),
                   "A simple model has a low level."),
        Constraint("high is complex", Implies(level == "high", physics == "complex"),
                   "A high level needs complex physics."),
        Constraint("complex is tiled", Implies(physics == "complex", tiles >= 2),
                   "Complex physics needs at least two tiles."),
        Constraint("a core per tile", tiles <= cores, "Each tile needs a core."),
    ]
    pipeline = [Stage("Mode", ["mode"]), When(mode == "detailed", [Stage("Level", ["level"])]),
                Stage("Physics", ["physics"]), Stage("Resources", ["tiles", "cores"])]
    return Spec([mode, level, physics, tiles, cores], constraints, [], pipeline)


# Values from text and back, for each kind of variable


@pytest.mark.parametrize("variable, value, wrong, accepted, refused", [
    (ExternalVar("name", word_only=True), "foo", (1, "bar!"),
     {"bar": "bar", "foo_bar/123": "foo_bar/123"}, {"bar!": "not a single word"}),
    (NumericVar("n", "int"), 1, ("foo",), {"2": 2, "": None, " -3 ": -3},
     {"foo": "not an integer", "2.5": "not an integer"}),
    (NumericVar("x", "real"), 0.1, ("foo",), {"-0.2": -0.2, "1e-3": 0.001, "2": 2.0},
     {"foo": "not a real number", "nan": "not a real number"}),
], ids=["word-only name", "integer", "real"])
def test_text_of_a_value(variable, value, wrong, accepted, refused):
    """A value of the wrong kind raises, e.g., a word-only name refuses a value that is not a
    word from a script too. A text sets the value it names, and the display shows the value's
    text; the empty text clears it. A text that names no value is refused with the reason.
    Neither refusal changes the value."""
    view = one_stage(variable).views[variable.name]
    view.value = value
    for other in wrong:
        with pytest.raises(Refused) as error:
            view.value = other
        assert error.value.result.reason == NOT_A_VALUE and view.value == value
    for text, named in accepted.items():
        assert view.change(text) and view.value == named
        assert view.display().text == ("" if named is None else str(named))
    for text, problem in refused.items():
        result = view.change(text)
        assert result.reason == NOT_A_VALUE and problem in result.message
        assert view.value == named


def test_some_of_var_takes_only_its_values():
    """A SomeOfVar takes a set of its values, and a set with another value is refused, so the
    value stays. Its text joins the elements by the separator, in the order of the values, and
    the empty text is the empty set. Without a separator, the value has no text."""
    view = one_stage(SomeOfVar("d", ("a", "b", "c"), separator="%")).views["d"]
    view.value = ("b",)
    with pytest.raises(Refused):
        view.value = {"d"}
    assert view.value == {"b"} and view.check({"d"}).reason == NOT_A_VALUE
    # A message lists a set in the order of the values, whatever order Python keeps it in
    assert view.check({"c", "a", "d"}).message == (
        "d cannot be 'a', 'c' and 'd' together: 'd' is not one of its values.")
    assert view.change("c%a") and view.value == {"a", "c"} and view.display().text == "a%c"
    result = view.change("a%d%e")
    assert result.reason == NOT_A_VALUE and "'d', 'e' are not among its values" in result.message
    assert view.value == {"a", "c"} and view.change("") and view.value == frozenset()
    assert [o.value for o in view.display().options] == ["a", "b", "c"]
    plain = one_stage(SomeOfVar("p", ("a", "b"))).views["p"]
    assert plain.change("a").reason == NOT_A_VALUE
    assert plain.apply({"a", "b"}) and plain.display().text == "a, b"


def test_a_value_is_stored_as_the_variable_declares_it():
    """A real given as an integer is stored as declared, so its text is that of an option."""
    view = one_stage(OneOfVar("f", (0.5, 1.0))).views["f"]
    view.value = 1
    assert view.value == 1.0 and view.display().text == "1.0" and view.change("1.0")


# A script, and what each stage status shows


def test_script_sets_values_in_stage_order():
    """A script sets the values stage by stage and reads the valid options before each. A
    skipped stage's value comes from the configuration, and a refused value raises with the
    reason."""
    runs = [
        ([("Mode", {"mode": "detailed"}), ("Level", {"level": "high"}),
          ("Physics", {"physics": "complex"}), ("Resources", {"tiles": 4, "cores": 4})],
         [("mode", ["simple", "detailed"]), ("level", ["low", "high"]),
          ("physics", ["complex"]), ("tiles", [2, 4]), ("cores", [])], "high"),
        ([("Mode", {"mode": "simple"}), ("Physics", {"physics": "simple"}),
          ("Resources", {"tiles": 1, "cores": 2})],
         [("mode", ["simple", "detailed"]), ("physics", ["simple", "complex"]),
          ("tiles", [1, 2, 4]), ("cores", [])], "low"),
    ]
    for choices, seen, level in runs:
        session = start(model_spec())
        views, read = session.views, []
        for stage, values in choices:
            assert session.active == stage
            for name, value in values.items():
                read.append((name, views[name].valid_options))
                views[name].value = value
        assert read == seen and session.active is None and views["level"].value == level
    views = start(model_spec()).views
    for name, value in (("mode", "simple"), ("physics", "complex"), ("tiles", 4)):
        views[name].value = value
    with pytest.raises(Refused, match="Each tile needs a core; tiles = 4") as error:
        views["cores"].value = 2
    assert error.value.result.reason == INVALID and views["cores"].value is None


def test_what_each_stage_status_shows():
    """An active or closed stage shows values and validities. A stage not reached shows its
    status only. A skipped stage is hidden, and its view keeps the value from the
    configuration."""
    session = start(model_spec())
    views, stage_views = session.views, session.stage_views
    assert views["physics"].display() == Display("physics", None, "Physics", "not reached",
                                                 False, False, None, "", ())
    assert stage_views["Physics"].display() == StageDisplay("Physics", "not reached", False, ())
    assert views["mode"].change("simple")
    assert views["level"].display() == Display("level", None, "Level", "skipped", True, False,
                                               "low", "low", ())
    assert stage_views["Level"].display() == StageDisplay("Level", "skipped", True, ())
    assert views["mode"].display().options == (Option("simple", "simple", True),
                                               Option("detailed", "detailed", True))
    assert views["physics"].display().options == (Option("simple", "simple", True),
                                                  Option("complex", "complex", True))


def test_buttons_of_a_stage():
    """Defaults apply to the active stage with a default, revert to the active stage once it
    has choices, confirm to an active stage that waits for it, and reopen to a closed stage."""
    x, y = OneOfVar("x", ("a", "b"), default="a"), OneOfVar("y", ("a", "b"), default="a")
    z = OneOfVar("z", ("a", "b"))
    spec = Spec([x, y, z], [Constraint("different", x != y, "x and y differ.")], [],
                [Stage("First", ["x", "y"], "require-confirm"), Stage("Second", ["z"])])
    session = start(spec)
    first, second = session.stage_views["First"], session.stage_views["Second"]
    assert first.buttons == ("apply_defaults", "confirm") and second.buttons == ()
    result = first.confirm()
    assert result.reason == NOT_WAITING and "x, y" in result.message
    # The default of y is not valid once x has its default, so it is named and left unset
    result = first.apply_defaults()
    assert result and "y" in result.message and session.choices == {"x": "a"}
    assert first.buttons == ("apply_defaults", "revert", "confirm")
    assert session.views["y"].change("b") and first.confirm()
    assert first.buttons == ("reopen",) and second.buttons == ()
    assert session.views["z"].change("a") and second.buttons == ("reopen",)
    assert first.reopen() and session.choices == {"x": "a", "y": "b"}
    assert first.buttons == ("apply_defaults", "revert", "confirm") and second.buttons == ()
    assert first.revert() and session.choices == {} and session.active == "First"


# Reopening a stage, and drafts of a SomeOfVar


def test_reopening_a_stage_to_change_a_value():
    """A closed stage shows its values and validities but cannot be set; check can still
    answer as it would once the stage is reopened. Reopened, it keeps its values and shows the
    same validities and answers, the later stages lose their values, and a valid change closes
    it again. With require-confirm, it waits for a confirmation."""
    mode, physics = OneOfVar("mode", ("simple", "detailed")), OneOfVar("physics", ("a", "b"))
    steps = NumericVar("steps", "int", 1, 10)
    constraints = [Constraint("b is detailed", Implies(physics == "b", mode == "detailed"), "")]
    for policy in ((), {"require-confirm"}):
        pipeline = [Stage("Model", ["mode", "physics"], policy), Stage("Run", ["steps"])]
        session = start(Spec([mode, physics, steps], constraints, [], pipeline))
        views, model = session.views, session.stage_views["Model"]
        assert views["mode"].change("simple") and views["physics"].change("a")
        assert (not policy or model.confirm()) and views["steps"].change("5")
        shown = views["physics"].display()
        assert shown.options == (Option("a", "a", True), Option("b", "b", False))
        assert not shown.editable and "Reopen it first" in views["mode"].change("detailed").message
        with pytest.raises(Refused):
            views["mode"].value = "detailed"
        changes = (("mode", "detailed"), ("physics", "b"), ("physics", "a"), ("mode", None))
        assert views["mode"].check("detailed").reason == NOT_ACTIVE

        def answers():
            return [(bool(r), r.reason) for r in (views[n].check(v, reopened=True)
                                                   for n, v in changes)]

        before = answers()
        assert [ok for ok, _ in before] == [True, False, True, True]
        assert model.reopen() and session.choices == {"mode": "simple", "physics": "a"}
        assert answers() == before
        assert views["physics"].display() == dataclasses.replace(shown, status="active",
                                                                  editable=True)
        assert session.active == "Model" and model.buttons == ("revert", "confirm")
        assert views["mode"].change("detailed") and session.active == ("Model" if policy else "Run")
        assert session.choices == {"mode": "detailed", "physics": "a"}


def diagnostics(*rules):
    """Return a session with a SomeOfVar of three values, constrained by the rules."""
    d = SomeOfVar("d", ("energy", "mass", "heat"))
    return start(Spec([d], [Constraint(f"c{i}", rule(d), f"Rule {i}.")
                            for i, rule in enumerate(rules)], [], [Stage("Output", ["d"])]))


@pytest.mark.parametrize("rules, refused, applied", [
    ([lambda d: Or(Has(d, "energy"), Has(d, "mass"))], [{"heat"}], [{"heat", "energy"}, {"mass"}]),
    ([lambda d: Implies(Has(d, "energy"), Has(d, "mass")),
      lambda d: Implies(Has(d, "mass"), Has(d, "energy"))],
     [{"energy"}, {"mass"}], [{"energy", "mass"}, set()]),
], ids=["at least one of energy or mass", "energy and mass need each other"])
def test_drafts(rules, refused, applied):
    """Every option is shown as valid, since each can be among the chosen values. Yet some
    drafts cannot be applied: check refuses them, with the reason, and changes nothing. The
    others are applied, the second one after reopening the stage."""
    session = diagnostics(*rules)
    view = session.views["d"]
    assert view.validities == {"energy": True, "mass": True, "heat": True}
    for draft in refused:
        result = view.check(draft)
        assert result.reason == INVALID and "Rule" in describe(session, result)
    assert session.choices == {}
    for draft in applied:
        if session.status("Output") == "closed":
            assert session.stage_views["Output"].reopen()
        assert view.check(draft) and view.apply(draft) and view.value == draft
    assert session.status("Output") == "closed"


def test_the_validities_follow_a_draft():
    """With a draft, an option is valid if it can be in the draft while the other options stay
    in or out as the draft has them, not as the value has them: once x is applied, y, which
    excludes x, is crossed out; with x unticked in the draft, y is valid again. A set that
    check refuses is named in words."""
    g = SomeOfVar("g", ("none", "x", "y"))
    session = start(Spec([g], [
        Constraint("none or some", Has(g, "none") == Not(Or(Has(g, "x"), Has(g, "y"))),
                   "Choose none or at least one option, not both."),
        Constraint("x or y", Not(And(Has(g, "x"), Has(g, "y"))), "x and y exclude each other.")],
        [], [Stage("Glacier", ["g"]), Stage("After", [])]))
    view = session.views["g"]
    assert view.apply({"x"})

    def valid(draft=None):
        return {o.value: o.valid for o in view.display(draft).options}

    assert valid() == {"none": False, "x": True, "y": False}
    assert valid(frozenset()) == {"none": True, "x": True, "y": True}
    assert valid(frozenset({"y"})) == {"none": False, "x": False, "y": True}
    assert view.explain("x", frozenset({"y"})).assertions == {("constraint", "x or y")}
    assert view.value == {"x"}
    messages = {draft: view.check(frozenset(draft), reopened=True).message
                for draft in ((), ("x", "y"), ("none", "x"))}
    assert messages == {(): "g cannot be empty.", ("x", "y"): "g cannot be 'x' and 'y' together.",
                        ("none", "x"): "g cannot be 'none' and 'x' together."}


# Observers and frontends


def test_observers_get_a_new_display_after_each_accepted_transition():
    """Observers get the displays of the new state, nothing for a refusal, nothing after they
    stop, and cannot change the session."""
    session = start(model_spec())
    view, stage = session.views["physics"], session.stage_views["Physics"]
    got = []
    view.observe(got.append)
    stage.observe(got.append)
    assert session.views["mode"].change("simple")
    assert got == [view.display(), stage.display()] and got[1].status == "active"
    assert not session.views["mode"].change("other") and len(got) == 2
    view.unobserve(got.append)
    stage.unobserve(got.append)
    assert view.change("simple") and len(got) == 2
    view.observe(lambda display: session.stage_views["Mode"].revert())
    with pytest.raises(RuntimeError):
        stage.reopen()


def test_an_observer_that_raises_does_not_stop_the_others():
    """The transition is kept, every observer gets the new display, and then the first
    exception is raised."""
    session = start(model_spec())
    got = []

    def broken(display):
        raise KeyError("widget gone")

    session.views["mode"].observe(broken)
    session.views["physics"].observe(got.append)
    with pytest.raises(KeyError):
        session.views["mode"].apply("simple")
    assert session.choices == {"mode": "simple"} and got == [session.views["physics"].display()]


def test_views_are_equal_and_keep_their_session_alive():
    """Two lookups of a view give equal views, e.g., to find a widget by its view. Views of
    another variable or another session are not equal. A view, or the mapping of views, keeps
    its session usable, while the session keeps no view, even with observers, so it is freed
    as soon as nothing uses it."""
    session, other = start(model_spec()), start(model_spec())
    widgets = {session.views["mode"]: "dropdown", session.stage_views["Mode"]: "box"}
    assert widgets[session.views["mode"]] == "dropdown"
    assert widgets[session.stage_views["Mode"]] == "box"
    assert session.views["mode"] not in (session.views["level"], other.views["mode"])
    views = start(model_spec()).views
    assert views["mode"].change("simple") and views["physics"].display().editable
    for view in [*session.views.values(), *session.stage_views.values()]:
        view.observe(print)
    gone = weakref.ref(session)
    del session, view, widgets
    assert gone() is None


def test_displays_are_plain_data():
    """Displays and results turn into JSON, as a web page would receive them."""
    session = diagnostics(lambda d: Or(Has(d, "energy"), Has(d, "mass")))
    view = session.views["d"]

    def sent(item):
        return json.loads(json.dumps(dataclasses.asdict(item), default=sorted))

    refused = sent(view.check({"heat"}))
    assert refused["reason"] == INVALID
    assert refused["explanation"]["assertions"] == [["constraint", "c0"]]
    assert view.apply({"heat", "mass"})
    assert sent(view.display())["value"] == ["heat", "mass"]
    assert sent(view.display())["options"][0] == {"value": "energy", "text": "energy",
                                                  "valid": True}
    assert sent(session.stage_views["Output"].display())["buttons"] == ["reopen"]


def terminal(session, commands):
    """A small terminal frontend. Each command sets a variable from text ("set x text") or
    presses a button of a stage ("confirm Stage"). Return the screen after the commands: a
    refused command's text, then each stage that is not hidden, with its status and buttons,
    and its variables with their values and options, marked valid (+), invalid (-) or not
    decided (?)."""
    lines, marks = [], {True: "+", False: "-", None: "?"}
    for command in commands:
        word, name, *text = command.split(" ", 2)
        if word == "set":
            result = session.views[name].change(text[0] if text else "")
        else:
            result = getattr(session.stage_views[name], word)()
        if not result:
            lines.append(f"! {describe(session, result)}")
    for stage in session.stage_views.values():
        shown = stage.display()
        if not shown.hidden:
            lines.append(" ".join([f"{shown.name} [{shown.status}]", *shown.buttons]))
            for name in stage.variables:
                d = session.views[name].display()
                lines.append(" ".join([f"  {d.name} = {d.text}",
                                       *(marks[o.valid] + o.text for o in d.options)]))
    return lines


def test_a_terminal_frontend():
    """A frontend built from displays and text only. A refused command says why: its stage is
    not reached, its text names no value, or the value is invalid, with the constraint and the
    value that exclude it."""
    assert terminal(start(model_spec()), ["set tiles 2", "set mode simple", "set physics medium",
                                          "set physics complex", "set tiles 1",
                                          "set tiles 2"]) == [
        "! Variable 'tiles' cannot be set now: its stage 'Resources' is not reached.",
        "! physics cannot be 'medium': it is not the text of one of its values.",
        "! tiles cannot be 1. It is excluded by: Complex physics needs at least two tiles; "
        "physics = complex.",
        "Mode [closed] reopen",
        "  mode = simple +simple +detailed",
        "Physics [closed] reopen",
        "  physics = complex +simple +complex",
        "Resources [active] revert",
        "  tiles = 2 -1 +2 +4",
        "  cores = ",
    ]


# Displays after random changes


def frontend_step(session, rng, counts):
    """Make one random change through the views, as a frontend does: a button of a stage, a
    text, or a value. Check that a value is accepted exactly when check accepts it, that check
    accepts an option exactly when the display shows it as valid, and that a closed stage shows
    the validities it shows once reopened."""
    active = [v for v in session.views.values() if v.status == "active"]
    buttons = [s for s in session.stage_views.values() if s.buttons]
    roll = rng.random()
    if buttons and (roll < 0.15 or not active):
        stage = rng.choice(buttons)
        button = rng.choice(stage.buttons)
        before = [session.views[n].display().options for n in stage.variables]
        result = getattr(stage, button)()
        if button == "reopen" and result:
            counts["reopened"] += 1
            assert before == [session.views[n].display().options for n in stage.variables]
    elif roll < 0.22:
        result = rng.choice(active).change(rng.choice(["", "?", "-1", "x y"]))
    else:
        view = rng.choice(active)
        for option in view.display().options:
            if option.valid is not None and not isinstance(view.variable, SomeOfVar):
                assert option.valid == bool(view.check(option.value)), (view.name, option)
        value = rng.choice(candidates(view.variable))
        checked = view.check(value)
        if isinstance(view.variable, SomeOfVar) or rng.random() < 0.5:
            result = view.apply(value)
        else:
            result = view.change(view.codec.render(value))
        assert bool(result) == bool(checked) or UNDECIDED in (result.reason, checked.reason)
    counts["interactions"] += 1
    counts["refused"] += not result


def check_displays(session, last):
    """Check that each observed display equals a fresh one, and that a fresh display has the
    session's answers: the status of the stage, the value in the configuration, and the
    validities if the stage is active or closed."""
    for kind, views in (("variable", session.views), ("stage", session.stage_views)):
        for name, view in views.items():
            assert last[kind, name] == view.display()
    for name, view in session.views.items():
        shown = view.display()
        assert shown.status == session.status(view.stage)
        assert shown.value == session.configuration.get(name)
        shown_options = shown.status in ("active", "closed") and view.options
        expected = session.validities([name])[name] if shown_options else {}
        assert {o.value: o.valid for o in shown.options} == expected


def random_changes(interactions, seed):
    """Make random changes through the views of random specs, check the displays after each,
    and return the counts."""
    rng = random.Random(seed)
    counts = dict(specs=0, interactions=0, refused=0, reopened=0)
    while counts["interactions"] < interactions:
        # No time limit, so that two runs of the same check give the same answer
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                spec = random_session_spec(rng)
                session = start(spec, Engine(spec, timeout_ms=None))
        except SpecError:
            continue
        counts["specs"] += 1
        last = {}
        for kind, views in (("variable", session.views), ("stage", session.stage_views)):
            for name, view in views.items():
                last[kind, name] = view.display()
                view.observe(lambda display, key=(kind, name): last.__setitem__(key, display))
        for _ in range(rng.randint(20, 60)):
            frontend_step(session, rng, counts)
            check_displays(session, last)
    return counts


def test_displays_after_random_changes():
    """A short run of the changes below."""
    counts = random_changes(interactions=150, seed=20261109)
    assert counts["reopened"] > 0 and counts["refused"] > 0


@pytest.mark.slow
def test_displays_equal_fresh_queries_after_random_changes():
    """In 3,000 random changes through the views of random specs, every observed display
    equals a fresh one and the session's answers, a value is accepted exactly when the display
    shows it as valid, and a closed stage shows the validities it shows once reopened."""
    counts = random_changes(interactions=3_000, seed=20261110)
    print(f"\n{counts}")
    assert counts["reopened"] > 0
