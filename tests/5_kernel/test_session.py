"""Tests for the session: transitions, settling, the stage pipeline, query assumptions, startup
checks, undecided answers, and random interactions on random specs."""

import dataclasses
import itertools
import logging
import random
import warnings

import pytest
import z3
from z3 import And, Implies, Not, Or

from ProConPy.kernel.engine import Engine
from ProConPy.kernel.session import (INVALID, NOT_A_VALUE, NOT_ACTIVE, NOT_CLOSED, NOT_WAITING,
                                     UNDECIDED, UNKNOWN, Session)
from ProConPy.kernel.spec import (BoolVar, Choice, Constraint, ExternalVar, Has, In, NumericVar,
                                  OneOfVar, SomeOfVar, Spec, SpecError, Stage, Table, When,
                                  stages)


def start(spec, engine=None):
    """Return a session with the startup checks' time limit used in the tests."""
    return Session(spec, engine, check_timeout_ms=3_000)


# A stage that is skipped when its guard is false


@pytest.fixture
def coupled_spec():
    """Coupling, physics, a scheme asked only with coupling, and output. Without coupling the
    scheme is explicit."""
    coupling = OneOfVar("coupling", ("on", "off"))
    physics = OneOfVar("physics", ("simple", "complex"))
    scheme = OneOfVar("scheme", ("explicit", "implicit"))
    output = OneOfVar("output", ("daily", "monthly"))
    constraints = [Constraint("explicit without coupling",
                              Implies(coupling == "off", scheme == "explicit"), "")]
    pipeline = [Stage("Coupling", ["coupling"]), Stage("Physics", ["physics"]),
                When(coupling == "on", [Stage("Scheme", ["scheme"])]),
                Stage("Output", ["output"])]
    return Spec([coupling, physics, scheme, output], constraints, [], pipeline)


def uncoupled(spec):
    """Return a session with coupling off and simple physics, which skips the scheme."""
    session = start(spec)
    assert session.assign("coupling", "off") and session.assign("physics", "simple")
    return session


def test_skipped_stage_is_not_asked_and_its_implied_value_is_set(coupled_spec):
    session = uncoupled(coupled_spec)
    # The traversal lands on the stage after the scheme
    assert session.active == "Output" and session.status("Scheme") == "skipped"
    # Only the configuration has the scheme's implied value
    assert "scheme" not in session.choices and session.configuration["scheme"] == "explicit"


def test_stage_whose_guard_holds_is_asked(coupled_spec):
    session = start(coupled_spec)
    assert session.assign("coupling", "on") and session.assign("physics", "simple")
    assert session.active == "Scheme" and "scheme" not in session.configuration
    assert session.assign("scheme", "explicit") and session.active == "Output"


def test_revert_over_a_skipped_stage(coupled_spec):
    session = uncoupled(coupled_spec)
    # Reverting lands on the stage before the skipped one, and the implied value goes too
    assert session.revert("Physics") and session.active == "Physics"
    assert session.configuration == session.choices == {"coupling": "off"}


def test_skipped_stage_is_asked_after_a_new_choice(coupled_spec):
    session = uncoupled(coupled_spec)
    assert session.revert("Coupling") and session.active == "Coupling"
    assert session.assign("coupling", "on") and session.assign("physics", "complex")
    assert session.active == "Scheme"


# Startup checks


def choice_spec(parts, without_c=False):
    """Return a mode, then a Choice with one stage for each part of the mode's values."""
    mode = OneOfVar("mode", ("a", "b", "c"))
    whens = [When(In(mode, part), [Stage(f"S{i}", [f"v{i}"])]) for i, part in enumerate(parts)]
    constraints = [Constraint("no c", mode != "c", "")] if without_c else []
    return Spec([mode] + [BoolVar(f"v{i}") for i in range(len(parts))], constraints, [],
                [Stage("Mode", ["mode"]), Choice(whens)])


def test_choice_guards_exclude_each_other_and_cover_all_cases():
    with pytest.raises(SpecError, match="exclude each other") as error:
        start(choice_spec([["a", "b"], ["b", "c"]]))
    assert "the Choice before stage 'S0'" in str(error.value)
    assert 'mode == "a"' in str(error.value) and 'mode == "c"' in str(error.value)
    with pytest.raises(SpecError, match="cover all cases"):
        start(choice_spec([["a"], ["b"]]))
    # A constraint that excludes the gap closes it
    start(choice_spec([["a"], ["b"]], without_c=True))


def test_choice_guards_are_checked_under_the_path_condition():
    """Inside a When, the guards need to exclude each other and cover all cases only where
    the When holds."""
    mode, level = OneOfVar("mode", ("a", "b")), OneOfVar("level", ("low", "high"))
    x, y = BoolVar("x"), BoolVar("y")
    inner = Choice([When(level == "low", [Stage("X", ["x"])]),
                    When(And(level == "high", mode == "a"), [Stage("Y", ["y"])])])
    session = start(Spec([mode, level, x, y], [], [], [Stage("Mode", ["mode"]),
                                                       Stage("Level", ["level"]),
                                                       When(mode == "a", [inner])]))
    assert session.assign("mode", "b") and session.assign("level", "high")
    assert session.active is None


def preset_spec(manual_first=True, with_table=True):
    """A mode, then a Choice between setting physics by hand and choosing a preset, then a stage
    asked only for complex physics. A table gives physics for each preset."""
    mode = OneOfVar("mode", ("manual", "preset"))
    physics = OneOfVar("physics", ("simple", "complex"))
    preset = OneOfVar("preset", ("fast", "accurate", "quick"))
    tiles, cores = OneOfVar("tiles", (1, 4, 16)), NumericVar("cores", "int", 1, 64)
    table = Table("presets", ("preset", "physics"),
                  [("fast", "simple"), ("accurate", "complex"), ("quick", "simple")],
                  guard=mode == "preset")
    whens = [When(mode == "manual", [Stage("Physics", ["physics"])]),
             When(mode == "preset", [Stage("Preset", ["preset"])])]
    pipeline = [Stage("Mode", ["mode"]), Choice(whens if manual_first else whens[::-1]),
                When(physics == "complex", [Stage("Layout", ["tiles", "cores"])])]
    constraints = [Constraint("a core per tile", tiles <= cores, ""),
                   Constraint("complex physics is tiled",
                              Implies(physics == "complex", tiles != 1), "")]
    return Spec([mode, physics, preset, tiles, cores], constraints,
                [table] if with_table else [], pipeline)


def test_guard_variable_that_may_be_skipped_must_be_determined():
    with pytest.raises(SpecError, match="every guard variable is determined") as error:
        start(preset_spec(with_table=False))
    assert "'physics' of stage 'Physics', which may be skipped" in str(error.value)
    assert "'simple' or 'complex'" in str(error.value) or "'complex' or 'simple'" in \
        str(error.value)


@pytest.mark.parametrize("manual_first", [True, False], ids=["manual first", "preset first"])
def test_guard_over_a_skipped_stage_is_decided_by_a_table(manual_first):
    """The table determines physics from the preset, so the guard after the Choice is decided
    once the preset is chosen, whichever order the Choice lists its Whens in."""
    session = start(preset_spec(manual_first))
    # The startup checks asked whether physics is determined, then freed that solver
    assert session.engine.paired is None
    assert session.assign("mode", "preset") and session.assign("preset", "accurate")
    assert session.status("Physics") == "skipped" and "physics" not in session.choices
    assert session.configuration["physics"] == "complex" and session.active == "Layout"
    assert session.revert("Preset") and session.assign("preset", "quick")
    assert session.configuration["physics"] == "simple"
    assert session.status("Layout") == "skipped" and session.active is None


def test_unreachable_stage_is_rejected():
    mode, x = OneOfVar("mode", ("a", "b")), BoolVar("x")
    pipeline = [Stage("Mode", ["mode"]), When(mode == "b", [Stage("X", ["x"])])]
    with pytest.raises(SpecError, match="'X' can be reached.*mode == \"b\" contradicts"):
        start(Spec([mode, x], [Constraint("never b", mode != "b", "")], [], pipeline))
    with pytest.raises(SpecError, match="the theory has no solution"):
        start(Spec([mode, x], [Constraint("nothing", And(x, Not(x)), "")], [], pipeline))


def test_undecided_startup_check_stops_the_session():
    """No integers with m > 0 and n^2 = 2 m^2 exist, and the solver cannot show it within the
    limit, so whether the stage can be reached is not decided, and no session is created."""
    n, m, x = NumericVar("n", "int"), NumericVar("m", "int"), BoolVar("x")
    spec = Spec([n, m, x], [], [], [Stage("N", ["n", "m"]),
                                    When(And(m > 0, n * n == 2 * m * m), [Stage("X", ["x"])])])
    with pytest.raises(SpecError, match="not decided \\(stage 'X' can be reached\\).*200 ms"):
        Session(spec, check_timeout_ms=200)


@pytest.mark.parametrize("guard, accepted", [
    (lambda n, t: n / 0 == 5, False), (lambda n, t: n % n == 1, False),
    (lambda n, t: n ** n > 1, False), (lambda n, t: n ** 0 == 1, False),
    (lambda n, t: t[0] == z3.StringVal("a")[0], False),
    (lambda n, t: n / 2 > 1, True), (lambda n, t: n % 3 == 1, True),
    (lambda n, t: n ** 2 > 3, True), (lambda n, t: z3.SubString(t, 0, 1) == "a", True),
], ids=["n/0", "n%n", "n**n", "n**0", "t[0]", "n/2", "n%3", "n**2", "SubString"])
def test_guards_with_functions_left_open_are_rejected(guard, accepted):
    """z3 leaves 1/0, 1%0, 0**0 and "ab"[5] open, so a guard that may apply them is rejected."""
    n, t, y = NumericVar("n", "int", 0, 5), OneOfVar("t", ("ab", "b")), BoolVar("y")
    spec = Spec([n, t, y], [], [], [Stage("N", ["n", "t"]),
                                    When(guard(n, t), [Stage("Y", ["y"])])])
    if accepted:
        start(spec)
    else:
        with pytest.raises(SpecError, match="functions that z3 defines for every value"):
            start(spec)


# Transitions


def test_refusals(coupled_spec):
    session = start(coupled_spec)
    assert session.assign("physics", "simple").reason == NOT_ACTIVE
    assert session.clear("physics").reason == NOT_ACTIVE
    assert session.assign("nothing", "a").reason == UNKNOWN
    assert session.revert("Nowhere").reason == session.confirm("Nowhere").reason == UNKNOWN
    refused = session.assign("coupling", "maybe")
    assert refused.reason == NOT_A_VALUE and not refused and refused.explanation is None
    assert session.confirm("Coupling").reason == NOT_WAITING
    assert session.choices == {} and session.active == "Coupling"


def test_invalid_value_is_refused_with_an_explanation():
    x, n = OneOfVar("x", ("a", "b")), NumericVar("n", "int", 0, 5)
    session = start(Spec([x, n], [Constraint("b needs a large n", Implies(x == "b", n > 3), "")],
                         [], [Stage("N", ["n"]), Stage("X", ["x"])]))
    refused = session.assign("n", 9)
    assert refused.reason == INVALID and refused.explanation.assertions == {("bounds", "n")}
    assert session.assign("n", 2) and session.active == "X"
    refused = session.assign("x", "b")
    assert refused.reason == INVALID and refused.explanation.variables == {"n"}
    assert refused.explanation.assertions == {("constraint", "b needs a large n")}
    assert session.assign("n", 4).reason == NOT_ACTIVE


def test_confirm():
    x, path = OneOfVar("x", ("a", "b")), ExternalVar("path")
    session = start(Spec([x, path], [], [], [Stage("Run", ["x", "path"], "require-confirm")]))
    assert session.confirm("Run").reason == NOT_WAITING
    assert session.assign("path", "/any/where") and session.assign("x", "a")
    # Every value is set, but the stage waits for its confirmation
    assert session.active == "Run"
    assert session.confirm("Run") and session.active is None and session.confirmed == {"Run"}
    assert session.revert("Run") and session.confirmed == frozenset() and session.choices == {}


def test_some_of_var_takes_a_whole_subset():
    """Adding one value is judged as its validity shows it; removing one is judged too."""
    s = SomeOfVar("diagnostics", ("energy", "mass", "heat"))
    constraints = [Constraint("energy or mass", Or(Has(s, "energy"), Has(s, "mass")), ""),
                   Constraint("not both", Not(And(Has(s, "energy"), Has(s, "mass"))), "")]
    session = start(Spec([s], constraints, [],
                         [Stage("D", ["diagnostics"], "require-confirm")]))
    # Before any choice, each value is judged with the others free, so heat is shown as valid
    # although the subset {heat} alone is not
    assert session.validities(["diagnostics"])["diagnostics"]["heat"] is True
    assert session.assign("diagnostics", {"heat"}).reason == INVALID
    assert session.assign("diagnostics", {"energy"})
    assert session.validities(["diagnostics"]) == {
        "diagnostics": {"energy": True, "mass": False, "heat": True}}
    assert not session.assign("diagnostics", {"energy", "mass"})
    assert session.assign("diagnostics", ["energy", "heat"])
    refused = session.assign("diagnostics", {"heat"})
    assert ("constraint", "energy or mass") in refused.explanation.assertions
    assert session.choices == {"diagnostics": frozenset({"energy", "heat"})}


def test_callbacks_are_called_once_per_accepted_transition(coupled_spec):
    first, second = start(coupled_spec), start(coupled_spec)
    calls = []
    first.observe(lambda session: calls.append(session.active))
    assert first.assign("coupling", "off") and not first.assign("coupling", "maybe")
    assert first.assign("physics", "simple") and second.assign("coupling", "on")
    assert calls == ["Physics", "Output"]
    assert second.choices == {"coupling": "on"} and first.engine is not second.engine
    # A callback cannot change the state; a transition it starts that is refused changes nothing
    refusals = []

    def record(session):
        refusals.append(session.clear("output").reason)

    first.observe(record)
    assert first.assign("output", "daily") and refusals == [NOT_ACTIVE]
    first.unobserve(record)
    first.observe(lambda session: session.revert("Coupling"))
    with pytest.raises(RuntimeError, match="while the session notifies"):
        first.revert("Output")
    with pytest.raises(ValueError, match="another spec"):
        start(coupled_spec, Engine(preset_spec()))


# Settling


def test_value_set_by_skip_if_implied_goes_with_its_source():
    """A value set by skip-if-implied disappears when the choice it came from is reverted, and
    is not set when another choice leaves several values."""
    physics = OneOfVar("physics", ("simple", "complex"))
    scheme = OneOfVar("scheme", ("explicit", "implicit"))
    output = OneOfVar("output", ("daily", "monthly"))
    table = Table("schemes", ("physics", "scheme"),
                  [("simple", "explicit"), ("complex", "explicit"), ("complex", "implicit")])
    session = start(Spec([physics, scheme, output], [], [table],
                         [Stage("Physics", ["physics"]),
                          Stage("Scheme", ["scheme"], "skip-if-implied"),
                          Stage("Output", ["output"])]))
    assert session.assign("physics", "simple") and session.active == "Output"
    assert session.configuration["scheme"] == "explicit" and "scheme" not in session.choices
    assert session.revert("Physics") and "scheme" not in session.configuration
    assert session.assign("physics", "complex") and session.active == "Scheme"
    assert "scheme" not in session.configuration


def test_reopen_keeps_the_values_of_the_stage():
    """Reopening a closed stage keeps its values and unsets the stages after it. The stage
    stays active, although its variables have values, until the user changes one of them or
    confirms it; its policies do not close it. Only a closed stage can be reopened."""
    mode, physics = OneOfVar("mode", ("simple", "detailed")), OneOfVar("physics", ("a", "b"))
    steps, out = NumericVar("steps", "int", 1, 10), OneOfVar("out", ("x", "y"))
    session = start(Spec([mode, physics, steps, out],
                         [Constraint("b is detailed", Implies(physics == "b", mode == "detailed"),
                                     "")], [],
                         [Stage("Model", ["mode", "physics"], "skip-if-implied"),
                          Stage("Run", ["steps"], "require-confirm"), Stage("Out", ["out"])]))
    # With simple mode, physics is implied, so the policy closes Model
    assert session.assign("mode", "simple") and session.active == "Run"
    assert session.reopen("Run").reason == session.reopen("Out").reason == NOT_CLOSED
    assert session.assign("steps", 5) and session.confirm("Run") and session.assign("out", "x")
    assert session.reopen("Run") and session.active == "Run" and session.reopened == "Run"
    assert session.choices == {"mode": "simple", "steps": 5} and session.confirmed == frozenset()
    assert session.confirm("Run") and session.active == "Out" and session.reopened is None
    # The policy sets physics again, but Model stays active
    assert session.reopen("Model") and session.choices == {"mode": "simple"}
    assert session.active == "Model" and session.configuration["physics"] == "a"
    assert session.revert("Run") and session.reopened == "Model"
    # A change ends the hold: physics is no longer implied, so Model waits for it
    assert session.assign("mode", "detailed") and session.reopened is None
    assert session.active == "Model" and session.assign("physics", "b") and session.active == "Run"
    # Confirming a reopened stage without require-confirm records no confirmation
    assert session.reopen("Model") and session.confirm("Model") and session.active == "Run"
    assert session.confirmed == frozenset() and session.choices == {"mode": "detailed",
                                                                   "physics": "b"}
    assert session.reopen("Model") and session.revert("Model") and session.reopened is None
    assert session.choices == {}


def test_the_hold_of_a_reopened_stage_ends_when_its_choices_change():
    """The hold ends when the user's choices in the stage change: another value, a choice
    cleared, or a default applied, even one equal to the value a policy set. An assign of the
    same value, or a clear of a value a policy set, keeps it. Reopening another stage moves it,
    and reverting to an earlier stage ends it."""
    first, mode = OneOfVar("first", ("p", "q")), OneOfVar("mode", ("simple", "detailed"))
    physics = OneOfVar("physics", ("a", "b"), default="a")
    spec = Spec([first, mode, physics],
                [Constraint("b is detailed", Implies(physics == "b", mode == "detailed"), "")], [],
                [Stage("First", ["first"]), Stage("Model", ["mode", "physics"], "skip-if-implied")])

    def reopened():
        session = start(spec)
        assert session.assign("first", "p") and session.assign("mode", "simple")
        assert session.reopen("Model") and session.reopened == "Model"
        return session

    session = reopened()
    assert session.clear("physics") and session.assign("mode", "simple")
    assert session.reopened == "Model" and session.active == "Model"
    assert session.apply_defaults("Model") and session.reopened is None and session.active is None
    assert session.choices == {"first": "p", "mode": "simple", "physics": "a"}
    session = reopened()
    assert session.clear("mode") and session.reopened is None and session.active == "Model"
    session = reopened()
    assert session.reopen("First") and session.reopened == "First"
    session = reopened()
    assert session.revert("First") and session.reopened is None and session.choices == {}


def test_apply_defaults():
    """Applying defaults is the user's action on the active stage. Each valid default becomes a
    user choice, and one that is not valid is left unset and named. An applied default of an
    earlier stage restricts later choices like any choice, and can be replaced like one."""
    mode = OneOfVar("mode", ("fast", "exact"))
    physics = OneOfVar("physics", ("simple", "complex"), default="complex")
    scheme = OneOfVar("scheme", ("explicit", "implicit"), default="explicit")
    tiles = OneOfVar("tiles", (1, 4, 16))
    constraints = [Constraint("fast is simple", Implies(mode == "fast", physics == "simple"), ""),
                   Constraint("complex is tiled", Implies(physics == "complex", tiles != 1), "")]
    session = start(Spec([mode, physics, scheme, tiles], constraints, [],
                         [Stage("Mode", ["mode"]), Stage("Model", ["physics", "scheme"]),
                          Stage("Tiles", ["tiles"])]))
    assert session.apply_defaults("Model").reason == NOT_ACTIVE
    assert session.assign("mode", "fast") and session.active == "Model"
    # Nothing is applied until the user asks
    assert session.choices == {"mode": "fast"}
    result = session.apply_defaults("Model")
    assert result and "physics" in result.message and session.active == "Model"
    assert session.choices == {"mode": "fast", "scheme": "explicit"}
    assert session.revert("Mode") and session.assign("mode", "exact")
    assert session.apply_defaults("Model") and session.active == "Tiles"
    assert session.choices["physics"] == "complex"
    assert session.validities(["tiles"]) == {"tiles": {1: False, 4: True, 16: True}}
    assert session.assign("tiles", 1).explanation.variables == {"physics"}
    # The user replaces a default by reverting to its stage and choosing another value
    assert session.revert("Model") and session.active == "Model"
    assert session.assign("physics", "simple") and session.assign("scheme", "implicit")
    assert session.active == "Tiles" and session.assign("tiles", 1)


def test_auto_defaults():
    """A stage with auto-defaults gets its valid defaults as the user's choices when a
    transition makes it active, in that transition, and names the ones that are not valid. It
    waits for a confirmation, so the user can replace a default first. Clearing a default does
    not bring it back; reverting to the stage, or to an earlier stage, does, also when the
    earlier stage closes by itself, so that the stage is active before and after."""
    mode = OneOfVar("mode", ("fast", "exact"))
    machine = OneOfVar("machine", ("laptop", "cluster"), default="cluster")
    threads = OneOfVar("threads", (1, 64), default=64)
    path = ExternalVar("path")
    constraints = [Constraint("fast is serial", Implies(mode == "fast", threads == 1), "")]
    run = Stage("Run", ["machine", "threads", "path"], {"auto-defaults", "require-confirm"})
    spec = Spec([mode, machine, threads, path], constraints, [], [Stage("Mode", ["mode"]), run])
    session, events = start(spec), []
    session.observe(lambda s: events.append(dict(s.choices)))
    result = session.assign("mode", "fast")
    assert result and "threads" in result.message and session.active == "Run"
    assert events == [{"mode": "fast", "machine": "cluster"}]
    # The user replaces a default before confirming
    assert session.assign("machine", "laptop") and session.active == "Run"
    assert session.clear("machine") and "machine" not in session.choices
    assert session.revert("Run") and session.choices == {"mode": "fast", "machine": "cluster"}
    assert session.assign("threads", 1) and session.assign("path", "/run")
    assert session.confirm("Run") and session.active is None
    # Reopening keeps the stage's values; reverting to an earlier stage applies them again
    # when the stage becomes active
    assert session.reopen("Run") and session.choices["machine"] == "cluster"
    assert session.revert("Mode") and session.assign("mode", "exact")
    assert session.choices == {"mode": "exact", "machine": "cluster", "threads": 64}
    # An earlier stage that its policy closes: the revert leaves the same stage active
    only = OneOfVar("only", ("one",))
    implied = start(Spec([only, machine, path], [], [],
                         [Stage("Implied", ["only"], {"skip-if-implied"}),
                          Stage("Run", ["machine", "path"], {"auto-defaults", "require-confirm"}),
                          Stage("Done", [])]))
    assert implied.active == "Run" and implied.assign("machine", "laptop")
    assert implied.revert("Implied") and implied.active == "Run"
    assert implied.choices == {"machine": "cluster"}
    # A revert that leaves no stage active applies nothing
    assert implied.assign("path", "/run") and implied.confirm("Run") and implied.active is None
    assert implied.revert("Done") and implied.active is None
    # A first stage with auto-defaults gets them when the session is created
    first = start(Spec([machine, path], [], [],
                       [Stage("Run", ["machine", "path"], {"auto-defaults", "require-confirm"})]))
    assert first.choices == {"machine": "cluster"} and first.active == "Run"


def test_settling_does_not_depend_on_the_path(coupled_spec):
    """Two sequences of transitions that reach the same choices give the same settling, and the
    cached result equals settling from scratch."""
    first, second = start(coupled_spec), start(coupled_spec)
    for name, value in [("coupling", "on"), ("physics", "complex"), ("scheme", "implicit")]:
        first.assign(name, value)
    first.revert("Coupling")
    for session, choices in ((first, [("coupling", "off"), ("physics", "simple")]),
                             (second, [("coupling", "off"), ("physics", "complex")])):
        for name, value in choices:
            session.assign(name, value)
    second.revert("Physics")
    second.assign("physics", "simple")
    assert first.choices == second.choices
    assert first.settle() == second.settle() == first._settled == second._settled


# Query assumptions


def test_skipped_stage_values_come_only_from_closed_stages():
    """A table gives level from physics, and the skipped stage of level comes before the stage
    of physics. While that stage is active, level gets no value from it, so changing physics is
    not blocked; once the stage is closed, level is set, and no query about physics assumes it."""
    mode, level = OneOfVar("mode", ("simple", "advanced")), OneOfVar("level", ("basic", "full"))
    physics, tiles = OneOfVar("physics", ("simple", "complex")), OneOfVar("tiles", (1, 4))
    table = Table("levels", ("physics", "level"), [("simple", "basic"), ("complex", "full")])
    session = start(Spec([mode, level, physics, tiles], [], [table],
                         [Stage("Mode", ["mode"]),
                          When(mode == "advanced", [Stage("Tuning", ["level"])]),
                          Stage("Physics", ["physics", "tiles"])]))
    assert session.assign("mode", "simple") and session.assign("physics", "simple")
    assert session.active == "Physics" and "level" not in session.configuration
    assert session.assign("physics", "complex") and session.assign("tiles", 4)
    assert session.active is None and session.configuration["level"] == "full"
    assert "level" not in session.assumptions("physics")
    assert session.validities(["physics"]) == {"physics": {"simple": True, "complex": True}}


def test_queries_never_assume_values_of_skipped_stages():
    """With the manual stage before the preset stage, the preset sets physics in the skipped
    manual stage. No query assumes that value of physics: a query about the preset, whose stage
    is closed, would otherwise judge the presets by the physics the preset itself gave."""
    session = start(preset_spec(manual_first=True))
    assert session.assign("mode", "preset") and session.assign("preset", "accurate")
    assert session.status("Preset") == "closed" and session.configuration["physics"] == "complex"
    assert session.assumptions("preset") == {"mode": "preset", "preset": "accurate"}
    assert all(session.validities(["preset"])["preset"].values())
    # A later stage judges the same without it, and its explanation names the preset instead
    assumed = session.assumptions("tiles")
    assert "physics" not in assumed
    assert session.validities(["tiles"]) == session.engine.validities(
        {**assumed, "physics": "complex"}, ["tiles"]) == {"tiles": {1: False, 4: True, 16: True}}
    explanation = session.explain("tiles", 1)
    assert "preset" in explanation.variables and "physics" not in explanation.variables
    assert ("table", "presets") in explanation.assertions
    # The derived physics never explains why another preset is invalid
    assert session.revert("Preset") and session.assign("preset", "quick")
    assert session.explain("preset", "accurate") is None


# Undecided answers


def test_undecided_value_is_refused_without_explanation():
    """No integers with m > 0 and n^2 = 2 m^2 exist, and the solver cannot show it within the
    limit, so b is neither valid nor invalid."""
    x, n, m = OneOfVar("x", ("a", "b")), NumericVar("n", "int"), NumericVar("m", "int")
    hard = Constraint("square root", Implies(x == "b", And(m > 0, n * n == 2 * m * m)), "")
    spec = Spec([x, n, m], [hard], [], [Stage("X", ["x"]), Stage("N", ["n", "m"])])
    session = start(spec, Engine(spec, timeout_ms=200))
    refused = session.assign("x", "b")
    assert refused.reason == UNDECIDED and refused.explanation is None
    assert "did not decide" in refused.message and session.assign("x", "a")


def test_undecided_guard_refuses_the_transition(monkeypatch):
    """A guard variable without a value is decided from the theory. When the solver decides
    neither the variable's implied value nor the guard, a transition whose settling reaches the
    guard is refused, and the choices stay as they were."""
    x, k, y = OneOfVar("x", ("a", "b")), OneOfVar("k", ("k1", "k2")), BoolVar("y")
    session = start(Spec([x, k, y],
                         [Constraint("k1 unless a", Implies(x != "a", k == "k1"), "")], [],
                         [Stage("X", ["x"]), When(x == "a", [Stage("K", ["k"])]),
                          When(k == "k1", [Stage("Y", ["y"])])]))
    assert session.assign("x", "b") and session.active == "Y" and session.revert("X")
    monkeypatch.setattr(session.engine, "implied", lambda sigma, names: {})
    assert session.assign("x", "b") and session.active == "Y" and session.revert("X")
    monkeypatch.setattr(session.engine, "satisfiable", lambda sigma, formulas: None)
    refused = session.assign("x", "b")
    assert refused.reason == UNDECIDED and "k == \"k1\" cannot be decided" in refused.message
    assert session.choices == {} and session.active == "X"


def test_guard_over_a_real_that_a_float_cannot_hold():
    """The theory fixes r to 1/3 where its stage is skipped. A float cannot hold 1/3, so r gets
    no value, but the closed stages determine it, and the solver decides the guard r > 0."""
    mode, r, t = OneOfVar("mode", ("a", "b")), NumericVar("r", "real"), BoolVar("t")
    session = start(Spec([mode, r, t], [Constraint("third", Implies(mode == "a", 3 * r == 1), "")],
                         [], [Stage("Mode", ["mode"]), When(mode == "b", [Stage("R", ["r"])]),
                              When(r > 0, [Stage("T", ["t"])])]))
    assert session.valid("mode", "a") is True
    assert session.assign("mode", "a") and session.active == "T"
    assert session.status("R") == "skipped" and "r" not in session.configuration


@pytest.mark.parametrize("custom_first", [True, False], ids=["custom first", "standard first"])
def test_choice_status_does_not_depend_on_the_order_of_its_whens(custom_first):
    """Once a When of a Choice holds, the stages of the others are skipped, so the status and the
    configuration are the same whichever order the Choice lists its Whens in."""
    mode, x, alias = OneOfVar("mode", ("custom", "standard")), BoolVar("x"), \
        OneOfVar("alias", ("p", "q"))
    whens = [When(mode == "custom", [Stage("Custom", ["x"])]),
             When(mode == "standard", [Stage("Standard", ["alias"])])]
    session = start(Spec([mode, x, alias],
                         [Constraint("x when standard", Implies(mode == "standard", x), "")], [],
                         [Stage("Mode", ["mode"]),
                          Choice(whens if custom_first else whens[::-1])]))
    assert session.assign("mode", "standard") and session.active == "Standard"
    assert session.status("Custom") == "skipped"
    assert session.configuration == {"mode": "standard", "x": True}


# Random interactions on random specs


def random_session_spec(rng):
    """Return a random spec with a random pipeline, whose encoding keeps no atom as written.

    The pipeline puts the variables in random stages, wraps some stages in a When whose guard
    uses a variable of an earlier stage, and splits some into a Choice whose guards divide the
    values of an earlier OneOfVar. The constraints on the real variable compare it only with
    points of REAL_POINTS, so that its valid values always include one of them, except where
    its stage is skipped and a constraint may fix it to 1/3, which a float cannot hold.
    """
    a = OneOfVar("a", rng.sample(("p", "q", "r"), rng.randint(2, 3)))
    b, c = OneOfVar("b", ("p", "q")), OneOfVar("c", ("u", "v", "w"))
    k, flag = OneOfVar("k", (1, 2, 4)), BoolVar("flag")
    s, n = SomeOfVar("s", ("u", "v")), NumericVar("n", "int", 0, 5)
    rate = NumericVar("rate", "real", 0, 4)
    pick = rng.choice
    atoms = [
        lambda: a == pick(a.values), lambda: b != "q", lambda: c == pick(c.values),
        lambda: k == pick(k.values), lambda: a == b, lambda: Has(s, pick(s.values)),
        lambda: n > rng.randint(0, 5), lambda: k <= n, lambda: flag,
        lambda: 2 * k + n == 6, lambda: In(c, rng.sample(c.values, 2)),
        lambda: rate >= pick(REAL_POINTS), lambda: rate <= pick(REAL_POINTS),
        lambda: 2 * rate == pick((1, 2, 4)), lambda: rate >= n,
    ]
    constraints = []
    for i in range(rng.randint(2, 5)):
        parts = [pick(atoms)() for _ in range(rng.randint(1, 3))]
        while len(parts) > 1:
            parts.append(rng.choice([Or, Implies, Implies, And])(parts.pop(), parts.pop()))
        constraints.append(Constraint(f"c{i}", parts[0], ""))
    rows = rng.sample(list(itertools.product(b.values, c.values)), rng.randint(2, 5))
    tables = [Table("t", ("b", "c"), rows, guard=pick([None, a == a.values[0]]))]
    # Some variables have defaults, for apply_defaults
    defaults = {"a": a.values[-1], "b": "p", "c": "w", "k": 2, "flag": True,
                "s": frozenset({"v"}), "n": 3, "rate": 1.5, "path": "/default"}
    variables = [dataclasses.replace(v, default=defaults[v.name]) if rng.random() < 0.3 else v
                 for v in [a, b, c, k, flag, s, n, rate, ExternalVar("path")]]
    by_name = {v.name: v for v in variables}
    # Stages: a random partition of the variables in a random order
    names = rng.sample(list(by_name), len(by_name))
    nodes, asked, i = [], [], 0
    while i < len(names):
        size, j = rng.randint(1, 3), len(nodes)
        group, i = names[i:i + size], i + size
        policy = {word for word, p in (("require-confirm", 0.2), ("skip-if-implied", 0.3))
                  if rng.random() < p}
        if "require-confirm" in policy and rng.random() < 0.5:
            policy.add("auto-defaults")
        stage = Stage(f"S{j}", group, policy)
        guard_vars = [x for x in asked if not isinstance(by_name[x], (SomeOfVar, ExternalVar))]
        if not guard_vars or rng.random() >= 0.4:
            nodes.append(stage)
        # Guards over the real variable are favoured, so that some meet it without a value
        elif not isinstance(x := by_name["rate" if "rate" in guard_vars and rng.random() < 0.5
                                         else pick(guard_vars)], OneOfVar) or rng.random() < 0.5:
            guard = (x if isinstance(x, BoolVar) else x == pick(x.values)
                     if isinstance(x, OneOfVar) else x > pick(REAL_POINTS[:4]))
            nodes.append(When(guard, [stage]))
            # Often the stage's variables are fixed where it is skipped, so that later guards
            # can use them; a real one to 1/3, which a float cannot hold
            fixed = {name: (by_name[name] == by_name[name].values[0]
                            if isinstance(by_name[name], OneOfVar) else
                            3 * rate == 1 if name == "rate" else n == 2)
                     for name in group if isinstance(by_name[name], (OneOfVar, NumericVar))}
            constraints += [Constraint(f"fixed {name}", Implies(Not(guard), formula), "")
                            for name, formula in fixed.items()
                            if name == "rate" or rng.random() < 0.6]
        else:
            # A Choice: this stage for some values of x, another stage for the rest
            cut = rng.randint(1, len(x.values) - 1)
            other = Stage(f"S{j}b", [], {"require-confirm"} if rng.random() < 0.5 else ())
            nodes.append(Choice([When(In(x, x.values[:cut]), [stage]),
                                 When(In(x, x.values[cut:]), [other])]))
        asked += group
    return Spec(variables, constraints, tables, nodes)


#: The values of the real variable of the random specs that the interactions try.
REAL_POINTS = (0, 0.5, 1, 1.5, 2, 3, 4)


def candidates(variable):
    """Return every value a variable can be assigned in the random specs."""
    if isinstance(variable, NumericVar) and variable.type == "real":
        return list(REAL_POINTS)
    if isinstance(variable, OneOfVar):
        return list(variable.values)
    if isinstance(variable, SomeOfVar):
        return [frozenset(c) for r in range(len(variable.values) + 1)
                for c in itertools.combinations(variable.values, r)]
    if isinstance(variable, NumericVar):
        return list(range(variable.lower, variable.upper + 1))
    return [True, False] if isinstance(variable, BoolVar) else ["/some/path"]


class Counter(logging.Handler):
    """Counts the engine's warnings about undecided checks."""

    count = 0

    def emit(self, record):
        self.count += 1


def active_stage(session):
    """Return the active stage, or None."""
    return next((s for s in stages(session.spec.pipeline) if s.name == session.active), None)


def check_state(session, counts):
    """Check the invariants of a state: the choices and the configuration are consistent, the
    cache equals settling from scratch, a skipped stage has no choices, and the active stage
    has a move."""
    for values in (session.choices, session.configuration):
        answer = session.engine.consistent(values)
        counts["undecided"] += answer is None
        assert answer is not False, ("inconsistent", dict(values))
    assert session.settle() == session._settled
    assert all(session.configuration[n] == v for n, v in session.choices.items())
    for stage in stages(session.spec.pipeline):
        if session.status(stage.name) == "skipped":
            assert not set(stage.variables) & set(session.choices)
    stage = active_stage(session)
    if stage is None:
        return
    unassigned = [n for n in stage.variables if n not in session.configuration]
    for name in unassigned:
        answers = [session.valid(name, v) for v in candidates(session.spec.variable(name))]
        counts["undecided"] += None in answers and True not in answers
        assert True in answers or None in answers, ("dead end", stage.name, name)
    if not unassigned:
        assert session.reopened == stage.name or (
            "require-confirm" in stage.policy and stage.name not in session.confirmed)


def step(session, rng, counts):
    """Make one random transition and check what it returns: no value shown as valid is
    refused, and a refused value was shown as invalid, with an explanation that names only
    values the query assumed. A stage with auto-defaults that the transition makes active, or
    whose variables a revert unsets, has each of its defaults, or the default is not valid."""
    stage, roll, target = active_stage(session), rng.random(), None
    if stage is None or roll < 0.08:
        target = rng.choice(stages(session.spec.pipeline)).name
        if session.status(target) == "closed" and rng.random() < 0.5:
            result = session.reopen(target)
            target = None
        else:
            result = session.revert(target)
        assert result or result.reason == UNDECIDED, result
    elif roll < 0.16:
        waiting = ("require-confirm" in stage.policy or session.reopened == stage.name) and all(
            n in session.configuration for n in stage.variables)
        result = session.confirm(stage.name)
        assert bool(result) == waiting or result.reason == UNDECIDED, result
    elif roll < 0.21:
        result = session.apply_defaults(stage.name)
        assert result or result.reason == UNDECIDED, result
    elif roll < 0.27 or not stage.variables:
        result = session.clear(rng.choice(stage.variables)) if stage.variables else None
        assert result is None or result or result.reason == UNDECIDED, result
    else:
        name = rng.choice(stage.variables)
        values = candidates(session.spec.variable(name))
        shown = {v: session.valid(name, v) for v in values}
        valid = [v for v in values if shown[v] is True]
        # Mostly a value shown as valid, sometimes any value
        value = rng.choice(valid if valid and roll >= 0.4 else values)
        assumed = session.assumptions(name)
        result = session.assign(name, value)
        if result:
            assert shown[value] is True
        elif result.reason != UNDECIDED:
            counts["refused"] += 1
            assert result.reason == INVALID and shown[value] is False, (result, shown[value])
            assert result.explanation is None or result.explanation.variables <= set(assumed)
    counts["undecided"] += result is not None and not result and result.reason == UNDECIDED
    entered, order = active_stage(session), [s.name for s in stages(session.spec.pipeline)]
    # A revert unsets the variables of its target and of the stages after it
    cleared = target is not None and entered is not None and \
        order.index(target) <= order.index(entered.name)
    if (result and entered is not None and "auto-defaults" in entered.policy
            and session.reopened is None and (entered != stage or cleared)):
        for name in entered.variables:
            default = session.spec.variable(name).default
            if default is None:
                continue
            if session.choices.get(name) == default:
                counts["auto defaults"] += 1
            else:
                assert session.valid(name, default) is not True, (entered.name, name)


def complete(session, counts):
    """Complete a session by assigning a valid value to each open variable and confirming."""
    for _ in range(60):
        stage = active_stage(session)
        if stage is None:
            break
        unassigned = [n for n in stage.variables if n not in session.configuration]
        if not unassigned:
            assert session.confirm(stage.name)
            continue
        name = unassigned[0]
        value = next((v for v in candidates(session.spec.variable(name))
                      if session.valid(name, v) is True), None)
        result = session.assign(name, value) if value is not None else None
        if not result:
            assert result is None or result.reason == UNDECIDED, result
            counts["undecided"] += 1
            return False
    assert session.active is None
    assert session.engine.consistent(session.configuration) is not False
    return True


def random_interactions(interactions, seed):
    """Run random interactions on random specs and return the counts."""
    rng = random.Random(seed)
    counts = dict(specs=0, rejected=0, interactions=0, refused=0, undecided=0, sessions=0,
                  completed=0, **{"auto defaults": 0})
    counter, logger = Counter(), logging.getLogger("ProConPy.kernel.engine")
    logger.addHandler(counter)
    try:
        while counts["interactions"] < interactions:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error")
                    session = start(random_session_spec(rng))
            except SpecError:
                counts["rejected"] += 1
                continue
            assert not session.engine.encoding.kept
            counts["specs"] += 1
            for _ in range(3):
                check_state(session, counts)
                for _ in range(rng.randint(10, 60)):
                    step(session, rng, counts)
                    counts["interactions"] += 1
                    check_state(session, counts)
                counts["sessions"] += 1
                counts["completed"] += complete(session, counts)
                session.revert(rng.choice(stages(session.spec.pipeline)).name)
    finally:
        logger.removeHandler(counter)
    counts["undecided checks logged"] = counter.count
    return counts


def test_random_interactions():
    """A short run of the interactions below."""
    counts = random_interactions(interactions=250, seed=20261109)
    assert counts["completed"] == counts["sessions"] > 0


@pytest.mark.slow
def test_backtrack_freeness_on_random_specs():
    """In 10,000 random interactions on random specs with random pipelines, no state is
    inconsistent, the active stage always has a move, no value shown as valid is refused, and
    every session can be completed. It takes about half a minute, so it runs only with --all."""
    counts = random_interactions(interactions=10_000, seed=20261110)
    print(f"\n{counts}")
    assert counts["completed"] == counts["sessions"]
    assert counts["undecided"] < counts["interactions"] // 100
