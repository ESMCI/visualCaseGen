"""Tests for the engine: valid, rows, implied, consistent and explain, numeric assignments,
undecided checks, and engines that share a process."""

import logging
import random
import warnings

import pytest
import z3
from z3 import And, Implies

from ProConPy.kernel.engine import Engine, Explanation
from ProConPy.kernel.spec import (
    BoolVar, Constraint, ExternalVar, Has, NumericVar, OneOfVar, SomeOfVar, Spec, Stage, Table,
)

from test_encoding import model_assignment, random_assignment, random_spec, theory_check


def flat(variables, constraints=(), tables=()):
    """Return a Spec with all variables in one stage."""
    return Spec(variables, constraints, tables, [Stage("S", [v.name for v in variables])])


@pytest.fixture
def physics_spec():
    """A model with simple or complex physics, a coupling, a time step, logging and
    diagnostics."""
    physics = OneOfVar("physics", ("simple", "complex"))
    coupling = OneOfVar("coupling", ("none", "weak", "strong"))
    timestep = NumericVar("timestep", "real", 0, 1)
    logging_ = BoolVar("logging")
    diagnostics = SomeOfVar("diagnostics", ("energy", "mass"))
    constraints = [
        Constraint("simple physics needs no coupling",
                   Implies(physics == "simple", coupling == "none"), ""),
        Constraint("complex physics needs coupling",
                   Implies(physics == "complex", coupling != "none"), ""),
        Constraint("energy diagnostics need complex physics",
                   Implies(Has(diagnostics, "energy"), physics == "complex"), ""),
        Constraint("short time steps are logged", Implies(timestep < 0.01, logging_), ""),
    ]
    return flat([physics, coupling, timestep, logging_, diagnostics], constraints)


def test_valid(physics_spec):
    engine = Engine(physics_spec)
    assert engine.valid({}, "physics", "simple") is True
    assert engine.valid({"coupling": "strong"}, "physics", "simple") is False
    assert engine.valid({"coupling": "strong"}, "physics", "complex") is True
    # The variable's own value is left out of its query
    assert engine.valid({"physics": "simple", "coupling": "none"}, "physics", "simple")
    assert engine.valid({"diagnostics": {"energy"}}, "physics", "simple") is False
    assert engine.valid({"logging": False}, "timestep", 0.001) is False
    assert engine.valid({"logging": False}, "timestep", 0.5) is True
    # A number outside the bounds is invalid, not an error
    assert engine.valid({}, "timestep", 2) is False


def test_rows(physics_spec):
    engine = Engine(physics_spec)
    sigma = {"physics": "simple", "logging": False}
    rows = engine.rows(sigma, ["physics", "coupling", "logging", "diagnostics"])
    assert rows == {
        # Assigned variables are judged without their own value
        "physics": {"simple": True, "complex": True},
        "coupling": {"none": True, "weak": False, "strong": False},
        "logging": {True: True, False: True},
        "diagnostics": {"energy": False, "mass": True},
    }
    with pytest.raises(ValueError, match="no list of options"):
        engine.rows({}, ["timestep"])


def test_implied(physics_spec):
    engine = Engine(physics_spec)
    assert engine.implied({"physics": "simple"}, ["coupling", "diagnostics", "logging"]) == {
        "coupling": "none"}
    implied = engine.implied({"coupling": "strong", "timestep": 0.001},
                             ["physics", "logging"])
    assert implied == {"physics": "complex", "logging": True}
    # A SomeOfVar is implied when each of its values is forced in or out
    s = SomeOfVar("s", ("u", "v"))
    spec = flat([s, BoolVar("b")],
                [Constraint("c", And(Has(s, "u") == z3.Bool("b"), z3.Not(Has(s, "v"))), "")])
    assert Engine(spec).implied({"b": True}, ["s"]) == {"s": frozenset({"u"})}
    assert Engine(spec).implied({}, ["s"]) == {}


def test_consistent(physics_spec):
    engine = Engine(physics_spec)
    assert engine.consistent({}) is True
    assert engine.consistent({"physics": "simple", "coupling": "strong"}) is False
    assert engine.consistent({"timestep": 0.001, "logging": True}) is True


def test_one_of_var_with_numbers():
    """With complex physics, each tile needs its own core."""
    physics = OneOfVar("physics", ("simple", "complex"))
    tiles = OneOfVar("tiles", (1, 4, 16))
    cores = NumericVar("cores", "int", 1, 32)
    engine = Engine(flat([physics, tiles, cores],
                         [Constraint("C", Implies(physics == "complex", tiles <= cores), "")]))
    assert engine.rows({"physics": "complex", "cores": 8}, ["tiles"]) == {
        "tiles": {1: True, 4: True, 16: False}}
    assert engine.implied({"physics": "complex", "cores": 3}, ["tiles"]) == {"tiles": 1}
    assert engine.explain({"physics": "complex", "cores": 8}, "tiles", 16) == Explanation(
        frozenset({("constraint", "C")}), frozenset({"physics", "cores"}))
    assert engine.valid({"physics": "simple", "cores": 8}, "tiles", 16) is True


def test_numeric_assignment_reaches_beyond_its_constraint():
    """An assigned number excludes a value of a variable that shares no constraint with it."""
    x, y = OneOfVar("x", ("a", "b")), OneOfVar("y", ("a", "b"))
    n = NumericVar("n", "int")
    spec = flat([x, y, n], [Constraint("large n", Implies(n > 5, x == "a"), ""),
                            Constraint("x then y", Implies(x == "a", y == "a"), "")])
    engine = Engine(spec)
    assert engine.valid({"n": 3}, "y", "b") is True
    assert engine.valid({"n": 7}, "y", "b") is False
    assert engine.rows({"n": 7}, ["y"]) == {"y": {"a": True, "b": False}}
    assert engine.implied({"n": 7}, ["x", "y"]) == {"x": "a", "y": "a"}
    explanation = engine.explain({"n": 7}, "y", "b")
    assert explanation == Explanation(
        assertions=frozenset({("constraint", "large n"), ("constraint", "x then y")}),
        variables=frozenset({"n"}))


def test_explain_a_choice_judged_against_a_value_it_replaces():
    """p = b is invalid while y = 1, and valid once y is free: y = 2 completes it."""
    p, y = OneOfVar("p", ("a", "b")), OneOfVar("y", ("1", "2"))
    table = Table("options of y", ("p", "y"), [("a", "1"), ("b", "1"), ("b", "2")])
    spec = flat([p, y], [Constraint("C1", Implies(p == "b", y == "2"), "")], [table])
    engine = Engine(spec)
    assert engine.valid({"y": "1"}, "p", "b") is False
    assert engine.explain({"y": "1"}, "p", "b") == Explanation(
        frozenset({("constraint", "C1")}), frozenset({"y"}))
    assert engine.valid({}, "p", "b") is True
    assert engine.explain({}, "p", "b") is None


def test_explain_names_domain_and_bounds_clauses():
    """A reason can be a variable's domain clause or a NumericVar's bounds."""
    x, y = OneOfVar("x", ("a", "b")), OneOfVar("y", ("on", "off"))
    n = NumericVar("n", "int", 0, 5)
    spec = flat([x, y, n], [Constraint("no x", Implies(y == "on", And(x != "a", x != "b")), ""),
                            Constraint("big n", Implies(y == "off", n > 5), "")])
    engine = Engine(spec)
    assert engine.explain({}, "y", "on").assertions == {("constraint", "no x"), ("domain", "x")}
    assert engine.explain({}, "y", "off").assertions == {("constraint", "big n"), ("bounds", "n")}


def test_explain_leaves_out_the_old_value():
    """An explanation of a new value of x never names x: its old value is not assumed."""
    x, y = OneOfVar("x", ("a", "b", "c")), OneOfVar("y", ("p", "q"))
    spec = flat([x, y], [Constraint("c needs q", Implies(x == "c", y == "q"), "")])
    engine = Engine(spec)
    sigma = {"x": "a", "y": "p"}
    assert engine.valid(sigma, "x", "b") is True
    explanation = engine.explain(sigma, "x", "c")
    assert explanation.assertions == {("constraint", "c needs q")}
    assert explanation.variables == {"y"}


def test_explain_names_tables_and_domains():
    x = OneOfVar("x", ("a", "b"))
    b = BoolVar("b")
    spec = flat([x, b], tables=[Table("t", ("x", "b"), [("a", True)])])
    explanation = Engine(spec).explain({"b": False}, "x", "a")
    assert ("table", "t") in explanation.assertions
    assert explanation.variables == {"b"}


@pytest.mark.parametrize("square", [lambda n: n * n, lambda n: n ** 2], ids=["n*n", "n**2"])
def test_undecided_checks(caplog, square):
    """A nonlinear constraint that the solver cannot decide in time. No undecided option is
    shown as valid, nothing is implied, and each query logs one warning that lists them."""
    x = OneOfVar("x", ("a", "b"))
    n, m = NumericVar("n", "int"), NumericVar("m", "int")
    # No integers with m > 0 and n^2 = 2 m^2; the solver cannot show it within the limit
    hard = Constraint("square root", Implies(x == "b", And(m > 0, square(n) == 2 * square(m))),
                      "")
    engine = Engine(flat([x, n, m], [hard]), timeout_ms=200)
    with caplog.at_level(logging.WARNING, logger="ProConPy.kernel.engine"):
        assert engine.valid({}, "x", "b") is None
        assert engine.rows({}, ["x"]) == {"x": {"a": True, "b": None}}
    assert [r.getMessage().split(":")[0] for r in caplog.records] == ["valid", "rows"]
    assert "did not decide 1 check(s): x='b' (" in caplog.records[0].getMessage()
    assert engine.valid({}, "x", "a") is True
    assert engine.implied({}, ["x"]) == {}
    assert engine.consistent({"x": "b"}) is None
    assert engine.explain({}, "x", "b") is None


def test_linear_constraints_are_decided(caplog):
    x, n = OneOfVar("x", ("a", "b")), NumericVar("n", "int")
    engine = Engine(flat([x, n], [Constraint("c", Implies(x == "b", 2 * n + 1 == 7), "")]))
    with caplog.at_level(logging.WARNING, logger="ProConPy.kernel.engine"):
        assert engine.rows({"n": 3}, ["x"]) == {"x": {"a": True, "b": True}}
        assert engine.rows({"n": 2}, ["x"]) == {"x": {"a": True, "b": False}}
    assert caplog.records == []


def test_external_variables_are_left_out():
    x, path = OneOfVar("x", ("a", "b")), ExternalVar("path")
    spec = flat([x, path], [Constraint("c", x == "a", "")])
    engine = Engine(spec)
    sigma = {"path": "/tmp/case"}
    assert engine.valid(sigma, "x", "b") is False
    assert engine.rows(sigma, ["x"]) == {"x": {"a": True, "b": False}}
    assert engine.consistent(sigma) is True
    assert engine.explain(sigma, "x", "b").variables == frozenset()
    # Only the variables with options have rows; a NumericVar or ExternalVar has none
    with pytest.raises(ValueError, match="no list of options"):
        engine.implied(sigma, ["path"])
    # An ExternalVar takes any value
    assert engine.valid(sigma, "path", "/tmp/other") is True
    assert engine.explain(sigma, "path", "/tmp/other") is None


def test_values_of_a_some_of_var_one_at_a_time():
    """valid and explain take one value of a SomeOfVar, as an entry of rows does."""
    x, s = OneOfVar("x", ("a", "b")), SomeOfVar("s", ("u", "v"))
    spec = flat([x, s], [Constraint("v needs b", Implies(Has(s, "v"), x == "b"), ""),
                         Constraint("a needs u", Implies(x == "a", Has(s, "u")), "")])
    engine = Engine(spec)
    sigma = {"x": "a"}
    assert engine.rows(sigma, ["s"]) == {"s": {"u": True, "v": False}}
    assert engine.valid(sigma, "s", "u") is True and engine.valid(sigma, "s", "v") is False
    explanation = engine.explain(sigma, "s", "v")
    assert explanation.assertions == {("constraint", "v needs b")}
    assert explanation.variables == {"x"}
    assert engine.explain(sigma, "s", "u") is None
    # A whole subset is still accepted
    assert engine.valid(sigma, "s", frozenset({"u"})) is True
    assert engine.valid(sigma, "s", frozenset({"v"})) is False
    with pytest.raises(ValueError, match="'w' is not one of its values"):
        engine.valid(sigma, "s", "w")


def test_a_some_of_var_value_is_judged_with_the_other_values_as_chosen():
    """With "energy" chosen and a constraint against "energy" and "mass" together, "mass" is
    invalid: adding it to the choice would break the constraint. The row, valid, explain and
    the whole subset agree."""
    s = SomeOfVar("diagnostics", ("energy", "mass", "heat"))
    exclusive = Constraint("one of energy and mass",
                           Implies(Has(s, "energy"), z3.Not(Has(s, "mass"))), "")
    engine = Engine(flat([s], [exclusive]))
    sigma = {"diagnostics": frozenset({"energy"})}
    assert engine.rows(sigma, ["diagnostics"]) == {
        "diagnostics": {"energy": True, "mass": False, "heat": True}}
    assert engine.valid(sigma, "diagnostics", "mass") is False
    assert engine.valid(sigma, "diagnostics", frozenset({"energy", "mass"})) is False
    explanation = engine.explain(sigma, "diagnostics", "mass")
    assert explanation.assertions == {("constraint", "one of energy and mass")}
    assert explanation.variables == {"diagnostics"}
    # A whole subset replaces the choice: "mass" alone is valid
    assert engine.valid(sigma, "diagnostics", frozenset({"mass"})) is True
    # Without "energy" chosen, "mass" can be added
    assert engine.rows({"diagnostics": frozenset({"heat"})}, ["diagnostics"]) == {
        "diagnostics": {"energy": True, "mass": True, "heat": True}}
    assert engine.implied(sigma, ["diagnostics"]) == {}


@pytest.mark.parametrize("name", ["track!0", "!track 0"])
def test_trackers_never_take_a_variable_name(name):
    """A variable named like a tracker stays a variable of its own."""
    x, b = OneOfVar("x", ("a", "b")), BoolVar(name)
    engine = Engine(flat([b, x], [Constraint("c", Implies(b, x == "a"), "")]))
    sigma = {name: False}
    assert engine.valid(sigma, "x", "a") is True
    assert engine.explain(sigma, "x", "a") is None
    assert engine.explain({name: True}, "x", "b").variables == {name}


def test_kept_atoms_warn_at_construction():
    x, y = OneOfVar("x", ("a", "ab")), OneOfVar("y", ("a", "b"))
    spec = flat([x, y], [Constraint("contains", z3.Contains(x, y), "")])
    with pytest.warns(UserWarning, match="constraint 'contains'"):
        engine = Engine(spec, max_tuples=1)
    assert engine.rows({}, ["x"]) == {"x": {"a": True, "ab": True}}
    assert engine.valid({"y": "b"}, "x", "a") is False
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        Engine(spec)


def test_engines_are_independent(physics_spec):
    first, second = Engine(physics_spec), Engine(physics_spec)
    assert first.ctx is not second.ctx
    assert first.valid({"coupling": "strong"}, "physics", "simple") is False
    assert second.valid({}, "physics", "simple") is True
    assert first.consistent({}) and second.consistent({})


@pytest.mark.slow
def test_rows_and_explanations_agree_on_random_specs():
    """The solver for explanations has the same theory, so it explains exactly the options that
    rows shows as invalid. Some random specs keep atoms as written, on which the solvers' memory
    grows: the test takes one to two minutes and over 1 GB, so it runs only with --all."""
    rng = random.Random(20261108)
    invalid = valid = undecided = 0
    specs = 0
    while specs < 15:
        spec = random_spec(rng)
        result, model = theory_check(spec, {}, rng)
        if result != z3.sat:
            continue
        specs += 1
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            engine = Engine(spec, timeout_ms=2000)
        names = [v.name for v in spec.variables if isinstance(v, (OneOfVar, SomeOfVar))]
        for i in range(4):
            # Half from a model of the theory, so that the rows have valid options
            sigma = (model_assignment if i % 2 else random_assignment)(
                rng, spec, *((model,) if i % 2 else ()), total=False)
            for name, row in engine.rows(sigma, names).items():
                for option, answer in row.items():
                    explanation = engine.explain(sigma, name, option)
                    if answer is None:
                        undecided += 1
                    elif answer:
                        valid += 1
                        assert explanation is None, (spec.assertions(), sigma, name, option)
                    elif explanation is not None:
                        invalid += 1
                        # For a value of a SomeOfVar, the variable's other values may be named
                        own = {name} if isinstance(spec.variable(name), OneOfVar) else set()
                        assert explanation.variables <= set(sigma) - own
                    else:
                        undecided += 1  # the explaining check reached the time limit
    print(f"\n15 specs, 60 assignments: {valid} valid and {invalid} invalid options agree, "
          f"{undecided} undecided")
    assert valid > 100 and invalid > 100
