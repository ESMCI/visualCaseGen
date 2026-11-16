"""Tests for the declarations of a spec: variables, formulas, constraints, tables and pipelines."""

import copy
import dataclasses
from fractions import Fraction

import pytest
import z3
from z3 import And, Implies, Not, Or

import ProConPy.kernel.spec as spec_module
from ProConPy.kernel.spec import (
    Assertion, BoolVar, Choice, Constraint, ExternalVar, Has, HasAny, HasAtMostOne, In, NumericVar,
    OneOfVar, SomeOfVar,
    Spec, SpecError, Stage, Table, When, formula_variables, path_condition, stages,
    variables_before,
)

S = z3.String


def SET(name):
    """Return the z3 set constant of a SomeOfVar of strings named name."""
    return z3.Const(name, z3.SetSort(z3.StringSort()))


def set_of(*values):
    """Return the z3 set literal of the given strings."""
    result = z3.EmptySet(z3.StringSort())
    for value in values:
        result = z3.SetAdd(result, z3.StringVal(value))
    return result


def spec(variables, pipeline, constraints=(), tables=()):
    """Return a Spec with the arguments in a more convenient order."""
    return Spec(variables, constraints, tables, pipeline)


def flat(variables, constraints=(), tables=()):
    """Return a Spec with all variables in one stage."""
    return spec(variables, [Stage("S", [v.name for v in variables])], constraints, tables)


def bits(*names):
    """Return OneOfVars with the values "0" and "1"."""
    return [OneOfVar(name, ("0", "1")) for name in names]


def case(build, error, match, id):
    """Return a test case: calling build raises error with a message that matches."""
    return pytest.param(build, error, match, id=id)


# Variables and formulas


def test_variables_are_z3_constants():
    x = OneOfVar("x", ("0", "1"))
    assert x.eq(S("x")) and z3.is_const(x)
    assert SomeOfVar("s", ("a",)).eq(SET("s"))
    assert SomeOfVar("k", (1, 4)).eq(z3.Const("k", z3.SetSort(z3.IntSort())))
    assert NumericVar("n", "int").eq(z3.Int("n"))
    assert NumericVar("t", "real").eq(z3.Real("t"))
    assert BoolVar("b").eq(z3.Bool("b"))
    # Comparing builds a formula, which prints with the variable's name
    assert str(x == "1") == 'x == "1"'
    assert (x == "1").eq(S("x") == "1")


def test_variables_in_sets_and_dictionaries():
    # As for z3 constants, the same name and sort count as the same
    a = OneOfVar("x", ("0", "1"))
    b = OneOfVar("x", ("p",), label="another declaration")
    assert hash(a) == hash(b) and bool(a == b)
    assert not bool(a == OneOfVar("y", ("0", "1")))
    assert len({a, b, NumericVar("x", "int")}) == 2
    # ExternalVars are not z3 constants and compare like other objects
    p = ExternalVar("p")
    assert p == p and p != ExternalVar("p") and len({p, ExternalVar("p")}) == 2


def test_comparisons_through_a_conversion_and_in_a_distinct():
    """A literal compared with a OneOfVar through ToReal, or in a Distinct of any number of
    terms, is checked like any other, and accepted when it is a value."""
    tiles = OneOfVar("tiles", (1, 4, 16))
    flat([tiles], [Constraint("C", And(tiles == 4.0, z3.Distinct(tiles, 1, 16)), "m")])


def test_one_of_var_with_numbers():
    tiles = OneOfVar("tiles", (1, 4, 16), default=4)
    ratio = OneOfVar("ratio", [0.1, 1, 2.5])
    physics = OneOfVar("physics", ("simple", "complex"))
    assert (tiles.type, ratio.type, physics.type) == ("int", "real", "str")
    assert tiles.eq(z3.Int("tiles")) and ratio.eq(z3.Real("ratio")) and physics.eq(S("physics"))
    assert isinstance(tiles, OneOfVar) and isinstance(ratio, OneOfVar)
    assert repr(tiles) == "OneOfVar(name='tiles', default=4, label=None, values=(1, 4, 16))"
    # Numbers compare and combine as z3 integers and reals
    cores = NumericVar("cores", "int")
    assert (tiles <= cores).eq(z3.Int("tiles") <= z3.Int("cores"))
    s = flat([tiles, ratio, cores], [Constraint(
        "c", And(tiles == 4, ratio == 0.1, ratio != 1, In(tiles, [1, 16]), tiles + cores > 2), "")])
    domains = {a.name: a.formula for a in s.assertions() if a.kind == "domain"}
    assert domains["tiles"].eq(Or(z3.Int("tiles") == 1, z3.Int("tiles") == 4,
                                  z3.Int("tiles") == 16))
    assert domains["ratio"].eq(Or(z3.Real("ratio") == 0.1, z3.Real("ratio") == 1,
                                  z3.Real("ratio") == 2.5))
    # z3 reads 0.1 from its decimal text, so it is exactly 1/10
    assert domains["ratio"].arg(0).arg(1).as_fraction() == Fraction(1, 10)


def test_variable_kinds_store_their_fields():
    physics = OneOfVar("physics", ["simple", "complex"], default="simple", label="Physics")
    features = SomeOfVar("features", ["logging", "profiling"], default=["logging"])
    courant = NumericVar("courant", "real", 0, 1, default=1e-6)
    path = ExternalVar("path", default="/tmp/out")
    assert physics.values == ("simple", "complex") and physics.label == "Physics"
    assert features.default == frozenset({"logging"})
    assert (courant.type, courant.lower, courant.upper) == ("real", 0, 1)
    assert path.default == "/tmp/out" and path.label is None
    assert BoolVar("b").default is None and BoolVar("b", default=False).default is False
    with pytest.raises(AttributeError):
        physics.values = ("simple",)


def test_has():
    formula = Has(SET("features"), "logging")
    assert str(formula) == 'features["logging"]'
    assert formula.eq(z3.IsMember(z3.StringVal("logging"), SET("features")))
    assert formula_variables(formula) == {"features"}
    assert str(Has(SomeOfVar("k", (1, 4)), 4)) == "k[4]"


@pytest.mark.parametrize("value, holds", [
    (("LT",), True), (("CSO", "LT"), True), (("LTX",), False), (("MT", "LTX"), False),
    ((), False),
])
def test_has_is_set_membership(value, holds):
    s = SET("s")
    formula = z3.substitute(Has(s, "LT"), (s, set_of(*value)))
    assert z3.is_true(z3.simplify(formula)) == holds


@pytest.mark.parametrize("value, any_of_ab, at_most_one_of_abc", [
    ((), False, True), (("a",), True, True), (("b", "x"), True, True), (("x",), False, True),
    (("a", "b"), True, False), (("a", "c", "x"), True, False),
])
def test_has_any_and_has_at_most_one(value, any_of_ab, at_most_one_of_abc):
    """HasAny holds when the set holds one of the values or more, and HasAtMostOne when it
    holds at most one of them."""
    s = SET("s")

    def holds(formula):
        return z3.is_true(z3.simplify(z3.substitute(formula, (s, set_of(*value)))))

    assert holds(HasAny(s, ["a", "b"])) == any_of_ab
    assert holds(HasAtMostOne(s, ["a", "b", "c"])) == at_most_one_of_abc


def test_has_any_and_has_at_most_one_of_few_values():
    """HasAny of no values is false, as In of no values is, and HasAtMostOne of fewer than two
    values is true; each is the formula that its description names."""
    s = SET("s")
    assert HasAny(s, []).eq(z3.BoolVal(False))
    assert HasAny(s, ["a"]).eq(Or(Has(s, "a")))
    assert HasAtMostOne(s, []).eq(z3.BoolVal(True)) and HasAtMostOne(s, ["a"]).eq(z3.BoolVal(True))
    assert HasAtMostOne(s, ["a", "b"]).eq(And(Not(And(Has(s, "a"), Has(s, "b")))))
    assert formula_variables(HasAny(s, ["a", "b"])) == {"s"}


def test_in():
    x, n, t = S("x"), z3.Int("n"), z3.Real("t")
    assert In(x, ["a", "b"]).eq(Or(x == "a", x == "b"))
    assert In(n, (1, 2)).eq(Or(n == 1, n == 2))
    assert In(t, [0.5]).eq(Or(t == 0.5))
    assert In(x, []).eq(z3.BoolVal(False))


def test_formula_variables():
    x, y, n = S("x"), S("y"), z3.Int("n")
    formula = Or(x == y, Not(Has(SET("s"), "a")), Implies(n < 3, And(x == "1", x != "2")))
    assert formula_variables(formula) == {"x", "y", "s", "n"}
    assert formula_variables(z3.BoolVal(True)) == frozenset()
    # The bound variable of a quantifier is not a spec variable
    bound = z3.Const("e", z3.StringSort())
    quantified = z3.ForAll([bound], Implies(z3.Contains(bound, "%a%"), x == bound))
    assert formula_variables(quantified) == {"x"}


# Constraints, tables and stages


def test_constraint_and_table_store_their_fields():
    x, n = S("x"), z3.Int("n")
    formula = Implies(Or(x == "1", x == "2"), n > 2)
    assert Constraint("C1", formula, "message") == Constraint("C1", formula, "message")
    table = Table("t", ["x", "s"], [["0", {"a"}], ("1", ["a", "b"]), ("0", ())],
                  provenance="a list")
    assert table.columns == ("x", "s")
    assert table.rows == (("0", frozenset({"a"})), ("1", frozenset({"a", "b"})), ("0", frozenset()))
    assert table.guard is None and hash(table) == hash(table)


def test_constraint_provenance():
    formula = S("x") == "1"
    assert Constraint("C", formula, "message").provenance == ""
    assert Constraint("C", formula, "message", "a list").provenance == "a list"
    with pytest.raises(TypeError, match="provenance of constraint 'C' must be a string"):
        Constraint("C", formula, "message", provenance=None)


def test_set_cells_are_built_once(monkeypatch):
    """The formula of a set cell, or of a set in a constraint's text comparison, is built once
    per call of assertions()."""
    built, subset_is = [], spec_module._subset_is

    def counted(variable, elements, tests):
        built.append(elements)
        return subset_is(variable, elements, tests)

    monkeypatch.setattr(spec_module, "_subset_is", counted)
    diagnostics = SomeOfVar("diagnostics", ("mass", "energy"), separator="%")
    s = flat([diagnostics],
             [Constraint("C", z3.String("diagnostics") != "mass", "m")],
             [Table("t1", ("diagnostics",), [[{"mass"}]]),
              Table("t2", ("diagnostics",), [[{"mass"}], [{"energy"}]])])
    s.assertions()
    assert sorted(map(sorted, built)) == [["energy"], ["mass"]]
    s.assertions()
    assert len(built) == 4


def test_spec_write(tmp_path):
    physics = OneOfVar("physics", ("simple", "complex"))
    diagnostics = SomeOfVar("diagnostics", ("mass", "energy"))
    tiles = NumericVar("tiles", "int", lower=1)
    s = flat([physics, diagnostics, tiles],
             [Constraint("C", Implies(physics == "complex", tiles > 2), "m", "a note")],
             [Table("diagnostics by physics", ("physics", "diagnostics"),
                    [("simple", {"mass"}), ("complex", {"mass", "energy"})],
                    guard=tiles < 8, provenance="a list")])
    s.write(tmp_path / "out", header="from a test")
    out = tmp_path / "out"
    counts = "3 variables, 1 constraints, 1 tables"
    assert (out / "SPEC.txt").read_text() == f"from a test\n\n{counts}\n"
    assert (out / "variables.csv").read_text().splitlines() == [
        "name,kind,values", "physics,OneOfVar,simple|complex", "diagnostics,SomeOfVar,mass|energy",
        "tiles,NumericVar,"]
    constraints = (out / "constraints.txt").read_text()
    assert constraints.startswith("name: C\nprovenance: a note\nmessage: m\n(=> ")
    (out / "table_007_old.csv").write_text("from an earlier write")
    s.write(out)
    assert sorted(p.name for p in out.glob("table_*.csv")) == [
        "table_000_diagnostics_by_physics.csv"]
    assert (out / "table_000_diagnostics_by_physics.csv").read_text().splitlines() == [
        "# table: diagnostics by physics", "# guard: (< tiles 8)", "# provenance: a list",
        "physics,diagnostics", "simple,mass", "complex,energy|mass"]


def test_stage_policy():
    assert Stage("S", ["x"], "require-confirm").policy == {"require-confirm"}
    assert Stage("S", ["x"], ["require-confirm", "skip-if-implied"]).policy == \
        {"require-confirm", "skip-if-implied"}
    assert Stage("S", ()).policy == frozenset()


# Declarations that reject themselves when they are created

DECLARATION_ERRORS = [
    case(lambda: ExternalVar(""), TypeError, "non-empty string", "empty name"),
    case(lambda: OneOfVar("x", ()), SpecError, "'x' has no values", "OneOfVar without values"),
    case(lambda: SomeOfVar("x", ()), SpecError, "'x' has no values", "SomeOfVar without values"),
    case(lambda: OneOfVar("x", ("a", "b", "a")), SpecError, r"more than once: \['a'\]",
         "OneOfVar repeated value"),
    case(lambda: SomeOfVar("x", ("a", "b", "a")), SpecError, r"more than once: \['a'\]",
         "SomeOfVar repeated value"),
    case(lambda: SomeOfVar("s", ("a", ""), separator="%"), SpecError,
         "whose text is empty or contains its separator '%'", "empty element"),
    case(lambda: SomeOfVar("s", ("a", "b%c"), separator="%"), SpecError,
         "whose text is empty or contains its separator '%'", "element with separator"),
    case(lambda: SomeOfVar("s", ("a",), separator=""), TypeError, "separator .* non-empty",
         "empty separator"),
    case(lambda: OneOfVar("x", ("a", "b"), default="c"), SpecError,
         "default of OneOfVar 'x' is invalid: 'c' is not one of", "OneOfVar default"),
    case(lambda: SomeOfVar("y", ("a", "b"), default=("a", "c")), SpecError,
         "default of SomeOfVar 'y' is invalid: 'c' is not one of its values", "SomeOfVar default"),
    *[case(lambda d=d: NumericVar("n", "int", 0, 10, default=d), SpecError, problem,
           f"int default {d!r}")
      for d, problem in [(-1, "below the lower bound 0"), (11, "above the upper bound 10"),
                         (2.5, "not an integer"), (True, "not an integer")]],
    *[case(lambda d=d: NumericVar("t", "real", default=d), SpecError, "not a real number",
           f"real default {d!r}")
      for d in [Fraction(1, 2), float("inf"), float("nan"), "0.5"]],
    *[case(lambda d=d: BoolVar("b", default=d), SpecError,
           "BoolVar 'b' is invalid: .* is not True or False", f"bool default {d!r}")
      for d in [1, 0, "True"]],
    case(lambda: NumericVar("n", "float"), SpecError, "type 'float'", "unknown numeric type"),
    case(lambda: NumericVar("n", "real", 5, 1), SpecError, "lower bound 5 above upper bound 1",
         "bounds reversed"),
    case(lambda: Has(SET("s"), 1), TypeError, "invalid value: 1 is not a string",
         "Has value not a string"),
    case(lambda: Has("s", "a"), TypeError, "z3 expression", "Has on a name"),
    case(lambda: Has("", "a"), TypeError, "z3 expression", "Has on an empty name"),
    case(lambda: Has(z3.Int("n"), "a"), TypeError, "Has needs a set", "Has on an integer"),
    case(lambda: Has(S("s"), "a"), TypeError, "Has needs a set", "Has on a string"),
    case(lambda: HasAny(SET("s"), "ab"), TypeError, "not a string", "HasAny values as a string"),
    case(lambda: HasAny(SET("s"), ["a", 1]), TypeError, "1 is not a string", "HasAny mixed"),
    case(lambda: HasAny(S("s"), ["a"]), TypeError, "HasAny needs a set", "HasAny on a string"),
    case(lambda: HasAtMostOne(SET("s"), [1]), TypeError, "1 is not a string",
         "HasAtMostOne checks a value it does not pair"),
    case(lambda: HasAtMostOne("s", ["a", "b"]), TypeError, "z3 expression",
         "HasAtMostOne on a name"),
    case(lambda: In(S("x"), "ab"), TypeError, "not a string", "In values as a string"),
    case(lambda: In(S("x"), ["a", 1]), TypeError, "1 is not a string", "In mixed values"),
    case(lambda: In(z3.Int("n"), [1, 1.5]), TypeError, "not an integer", "In real for int"),
    case(lambda: In(z3.Int("n"), [True]), TypeError, "not an integer", "In bool for int"),
    case(lambda: In(z3.Real("t"), ["0.5"]), TypeError, "not a real number", "In str for real"),
    case(lambda: In(z3.Bool("b"), [True]), TypeError, "string, integer or real", "In on bool"),
    case(lambda: In("x", ["a"]), TypeError, "z3 expression", "In on a name"),
    case(lambda: Constraint("C1", "x" == "1", "message"), TypeError,
         "formula of constraint 'C1'", "constraint with a Python bool"),
    case(lambda: Constraint("C2", z3.Int("n") + 1, "message"), TypeError,
         "formula of constraint 'C2'", "constraint with an integer term"),
    case(lambda: Constraint("C3", True, "message"), TypeError, "formula of constraint 'C3'",
         "constraint with True"),
    case(lambda: Constraint("C4", z3.Bool("b", z3.Context()), "message"), TypeError,
         "formula of constraint 'C4' must be built in z3's main context",
         "constraint in another context"),
    case(lambda: Table("t", ("x", "y"), (("0", "0"), ("1",))), SpecError,
         "Table 't', row 1: 1 values for 2 columns", "table row width"),
    case(lambda: Table("t", ("x", "x"), ()), SpecError, r"more than once: \['x'\]",
         "table repeated column"),
    case(lambda: Stage("S", ("x",), {"confirm"}), SpecError,
         r"unknown policy words \['confirm'\]", "unknown policy word"),
    case(lambda: Stage("S", ("x",), {"apply-defaults"}), SpecError,
         r"unknown policy words \['apply-defaults'\]; expected words from "
         r"\['auto-defaults', 'require-confirm', 'skip-if-implied'\]",
         "apply-defaults is not a policy"),
    case(lambda: Stage("S", ("x",), {"auto-defaults"}), SpecError,
         "Stage 'S' has auto-defaults without require-confirm", "auto-defaults without confirm"),
    case(lambda: Stage("S", ("x", "x")), SpecError,
         "Stage 'S' lists these variables more than once", "stage repeated variable"),
    case(lambda: Choice([When(S("x") == "1", [Stage("S", ())])]), SpecError,
         "at least two Whens, not 1", "choice with one When"),
    case(lambda: When(S("x") == "1", []), SpecError, "has no nodes", "When without nodes"),
    case(lambda: When(S("x"), [Stage("S", ())]), TypeError, "guard of a When",
         "guard not a formula"),
    case(lambda: OneOfVar("x", ("a", 1)), TypeError,
         "must all be strings or all be numbers", "OneOfVar mixed values"),
    case(lambda: OneOfVar("x", (True, False)), TypeError, "all be numbers",
         "OneOfVar Boolean values"),
    case(lambda: OneOfVar("x", (0.5, float("inf"))), TypeError, "all be numbers",
         "OneOfVar infinite value"),
    case(lambda: OneOfVar("x", (1, 1.0)), SpecError, r"more than once: \[1\]",
         "OneOfVar repeated number"),
    case(lambda: OneOfVar("x", (1, 4), default=True), SpecError, "True is not an integer",
         "OneOfVar Boolean default"),
    case(lambda: OneOfVar("x", (1, 4), default="1"), SpecError, "'1' is not an integer",
         "OneOfVar text default for numbers"),
    case(lambda: SomeOfVar("s", (1, "a")), TypeError, "must all be strings",
         "SomeOfVar mixed values"),
    case(lambda: OneOfVar("n", range(1, 4)), TypeError, "must be a list or tuple",
         "OneOfVar values in a range"),
    case(lambda: SomeOfVar("s", {1, 2}), TypeError, "must be a list or tuple",
         "SomeOfVar values in a set"),
    case(lambda: SomeOfVar("k", (-1, 2), separator="-"), SpecError,
         r"text is empty or contains its separator '-': \['-1'\]", "number with separator"),
    case(lambda: SomeOfVar("k", (0.5, 1.5), separator="."), SpecError,
         "contains its separator '.'", "decimal point as separator"),
    case(lambda: Has(z3.Array("a", z3.IntSort(), z3.IntSort()), 1), TypeError,
         "Has needs a set", "Has on an array"),
    case(lambda: Has(z3.Const("b", z3.SetSort(z3.BoolSort())), True), TypeError,
         "Has needs a set of strings, integers or reals", "Has on a set of Booleans"),
]


@pytest.mark.parametrize("build, error, match", DECLARATION_ERRORS)
def test_declaration_error(build, error, match):
    with pytest.raises(error, match=match):
        build()


# Specs that the spec's checks reject


def numeric_bool_formula(formula):
    """Return a flat spec with x, an int n, a real t and a bool b, and one constraint."""
    variables = bits("x") + [NumericVar("n", "int"), NumericVar("t", "real"), BoolVar("b")]
    return flat(variables, [Constraint("C", formula, "message")])


def someof_formula(formula):
    """Return a flat spec with a SomeOfVar s (separator "%"), a OneOfVar x, and one constraint."""
    return flat([SomeOfVar("s", ("a", "b"), separator="%"), OneOfVar("x", ("a", "b"))],
                [Constraint("C", formula, "message")])


EXTERNAL = bits("x") + [ExternalVar("p")]
BOUND = z3.Const("e", z3.StringSort())

SPEC_ERRORS = [
    case(lambda: spec(bits("x"), []), SpecError, "pipeline of a spec has no nodes", "no stages"),
    case(lambda: spec([OneOfVar("x", ("0",)), ExternalVar("x")], [Stage("S", ["x"])]),
         SpecError, "More than one variable is named 'x'", "repeated variable name"),
    case(lambda: spec(bits("x", "y"), [Stage("S", ["x"]), Stage("S", ["y"])]), SpecError,
         "More than one stage is named 'S'", "repeated stage name"),
    case(lambda: flat(bits("x"), [Constraint("R", S("x") == "1", "m")], [Table("R", ("x",), ())]),
         SpecError, "More than one constraint or table is named 'R'", "constraint and table name"),
    case(lambda: spec(bits("x"), [Stage("S", ["x", "y"])]), SpecError,
         "Stage 'S' uses variable 'y', which is not declared", "stage variable not declared"),
    case(lambda: spec(bits("x", "y", "z"), [Stage("Mode", ["x"]),
                                            Choice([When(S("x") == "0", [Stage("A", ["y"])]),
                                                    When(S("x") == "1", [Stage("B", ["y"])])])]),
         SpecError, "Variable 'y' is in two stages: 'A' and 'B'", "variable in two stages"),
    case(lambda: spec(bits("x"), [Stage("S", ["x"]), When(S("q") == "1", [Stage("T", [])])]),
         SpecError, 'guard q == "1" of a When uses variable \'q\', which is not declared',
         "guard variable not declared"),
    case(lambda: flat(bits("x"), [Constraint("C", Implies(S("x") == "1", S("q") == "0"), "m")]),
         SpecError, "Constraint 'C' uses variable 'q', which is not declared",
         "constraint variable not declared"),
    *[case(lambda f=f: numeric_bool_formula(f), SpecError, expected, f"sort: {expected[:12]}")
      for f, expected in [
          (z3.Int("x") == 1, "OneOfVar 'x' as a Int constant; expected a String constant"),
          (z3.Real("n") < 1, "NumericVar 'n' as a Real constant; expected a Int constant"),
          (S("t") == "1", "NumericVar 't' as a String constant; expected a Real constant"),
          (S("b") == "1", "BoolVar 'b' as a String constant; expected a Bool constant"),
          (z3.Bool("x"), "OneOfVar 'x' as a Bool constant; expected a String constant"),
      ]],
    case(lambda: flat(bits("x"), [Constraint(
             "C", z3.Function("f", z3.StringSort(), z3.BoolSort())(S("x")), "m")]),
         SpecError, "applies the function 'f', which the formula declares", "foreign function"),
    *[case(lambda f=f: someof_formula(f), SpecError,
           f"Constraint 'C' uses the text of SomeOfVar 's' in {atom}; the text can appear only "
           f"in an equality with a literal", f"SomeOfVar text in {atom}")
      for f, atom in [
          (z3.Contains(S("s"), "a"), r'Contains\(s, "a"\)'),
          (S("s") == S("x"), "s == x"),
          (z3.Length(S("s")) > 1, r"Length\(s\)"),
      ]],
    *[case(lambda f=f: someof_formula(f), SpecError,
           f"Constraint 'C' uses SomeOfVar 's' in {atom}; a SomeOfVar can appear only in Has",
           f"SomeOfVar in {atom}")
      for f, atom in [
          (z3.IsSubset(SET("s"), set_of("a")), r"subset\(s, .*\)"),
          (SET("s") == set_of("a"), r"s == Store\(.*\)"),
      ]],
    case(lambda: flat([SomeOfVar("s", ("a", "b"))], [Constraint("C", S("s") == "a", "m")]),
         SpecError, r"as a String constant; expected a Set\(String\) constant or, as its text, "
         "a String constant, if it declares a separator", "SomeOfVar text without a separator"),
    case(lambda: flat(EXTERNAL, [Constraint("C", Implies(S("x") == "1", S("p") == "/tmp"), "m")]),
         SpecError, 'Constraint \'C\' uses ExternalVar \'p\' in p == "/tmp"; an ExternalVar '
         "cannot appear in a formula", "ExternalVar in a constraint"),
    case(lambda: spec(EXTERNAL, [Stage("S", ["p"]), When(S("p") == "/tmp", [Stage("T", ["x"])])]),
         SpecError, "guard .* of a When uses ExternalVar 'p'", "ExternalVar in a guard"),
    case(lambda: flat(EXTERNAL, tables=[Table("t", ("x", "p"), ())]), SpecError,
         "Table 't' has ExternalVar 'p' as a column", "ExternalVar as a table column"),
    case(lambda: flat(EXTERNAL, tables=[Table("u", ("x",), (("0",),), guard=S("p") == "/tmp")]),
         SpecError, "guard of table 'u' uses ExternalVar 'p'", "ExternalVar in a table guard"),
    case(lambda: flat(bits("x"), [Constraint("C", S("x") == "2", "m")]), SpecError,
         "uses OneOfVar 'x' in x == \"2\"; '2' is not one of its values",
         "OneOfVar literal not a value"),
    case(lambda: flat(bits("x"), [Constraint("C", S("x") != "yes", "m")]), SpecError,
         "'yes' is not one of its values", "OneOfVar != literal not a value"),
    case(lambda: flat(bits("x"), [Constraint("C", In(S("x"), ["0", "2"]), "m")]), SpecError,
         "uses OneOfVar 'x' in x == \"2\"; '2'", "In with a value not a value"),
    case(lambda: someof_formula(Has(SET("s"), "zz")), SpecError,
         r"uses SomeOfVar 's' in s\[\"zz\"\]; 'zz' is not one of its values",
         "Has value not a value"),
    case(lambda: someof_formula(And(Has(SET("s"), "yy"), Has(SET("s"), "zz"))), SpecError,
         r"uses SomeOfVar 's' in s\[\"yy\"\]; 'yy' is not one of its values",
         "two Has values not values: the first in printed order"),
    *[case(lambda formula=formula, guard=guard: flat(
               [SomeOfVar("s", ("a", "b")), OneOfVar("x", ("a", "b"))],
               [Constraint("C", And(Has(SET("s"), "a"), S("x") == "a"), "m"),
                Constraint("D", formula, "m")],
               [Table("t", ("x",), (("a",),), guard=guard)]),
           SpecError, match, f"shares a checked subterm: {id}")
      for formula, guard, match, id in [
          (Or(And(Has(SET("s"), "a"), S("x") == "a"), SET("s") == set_of("a")), None,
           r"Constraint 'D' uses SomeOfVar 's' in s == Store\(.*\); a SomeOfVar can appear only",
           "its own use of a variable"),
          (Or(And(Has(SET("s"), "a"), S("x") == "a"), S("x") == "zz"), None,
           "Constraint 'D' uses OneOfVar 'x' in x == \"zz\"; 'zz' is not one of its values",
           "its own comparison"),
          (S("x") == "b", Or(And(Has(SET("s"), "a"), S("x") == "a"), S("x") == "zz"),
           "guard of table 't' uses OneOfVar 'x' in x == \"zz\"; 'zz' is not",
           "a table guard"),
      ]],
    case(lambda: someof_formula(S("s") == "a%zz"), SpecError,
         r"uses SomeOfVar 's' in s == \"a%zz\"; 'zz' is not", "joined literal not values"),
    case(lambda: flat([SomeOfVar("s", ("a", "b"), separator="%"), OneOfVar("x", ("0", "1"))],
                      tables=[Table("t", ("x",), (("0",),), guard=S("s") == "zz")]),
         SpecError, "guard of table 't' uses SomeOfVar 's' in .*; 'zz' is not",
         "table guard literal not a value"),
    case(lambda: flat(bits("x"), tables=[Table("t", ("x", "q"), ())]), SpecError,
         "Table 't' uses variable 'q', which is not declared", "table column not declared"),
    case(lambda: flat(bits("x"), tables=[Table("t", ("x",), (("0",),), guard=S("q") == "1")]),
         SpecError, "guard of table 't' uses variable 'q'", "table guard variable not declared"),
    case(lambda: flat(bits("x"), tables=[Table("t", ("x",), (("0",), ("2",)))]), SpecError,
         "Table 't', row 1, column 'x': '2' is not one of its", "table value not a OneOfVar value"),
    case(lambda: flat([SomeOfVar("s", ("a", "b"))],
                      tables=[Table("t", ("s",), ((frozenset({"a", "c"}),),))]),
         SpecError, "column 's': 'c' is not one of its values", "table subset not a subset"),
    case(lambda: flat([BoolVar("b")], tables=[Table("t", ("b",), ((True,), (1,)))]), SpecError,
         "row 1, column 'b': 1 is not True or False", "table value not a bool"),
    case(lambda: spec(bits("x", "y"),
                      [Stage("S", ["x"]), When(S("y") == "1", [Stage("T", ["y"])])]),
         SpecError, "uses variable 'y' of stage 'T', which does not come before stage 'T', the "
         "first stage of a When", "guard variable inside its When"),
    case(lambda: spec(bits("x", "y"),
                      [When(S("y") == "1", [Stage("S", ["x"])]), Stage("T", ["y"])]),
         SpecError, "variable 'y' of stage 'T', which does not come before stage 'S'",
         "guard variable of a later stage"),
    # Stage A comes before stage B, but not before the Choice
    case(lambda: spec(bits("x", "y", "z"), [
             Stage("Mode", ["x"]),
             Choice([When(S("x") == "0", [Stage("A", ["y"])]),
                     When(And(S("x") == "1", S("y") == "1"), [Stage("B", ["z"])])])]),
         SpecError, "variable 'y' of stage 'A', which does not come before stage 'A', the first "
         "stage of a Choice", "Choice guard variable of an earlier When"),
    case(lambda: spec(bits("x", "y"), [Stage("S", ["x"]), When(S("y") == "1", [Stage("T", [])])]),
         SpecError, "uses variable 'y', which is in no stage", "guard variable in no stage"),
    case(lambda: spec(bits("x", "y"), [
             Stage("S", ["x"]),
             When(z3.Exists([BOUND], And(S("x") == BOUND, z3.PrefixOf("1", BOUND))),
                  [Stage("T", ["y"])])]),
         SpecError, "contains the quantified formula .*; formulas are quantifier-free",
         "quantified guard"),
    case(lambda: flat([BoolVar("b")],
                      [Constraint("C", z3.ForAll([z3.Int("a")], z3.Bool("b")), "")]),
         SpecError, "Constraint 'C' contains the quantified formula", "quantified constraint"),
    case(lambda: flat([OneOfVar("x", ("1",))], tables=[Table(
             "t", ("x",), [("1",)], guard=z3.Exists([BOUND], S("x") == BOUND))]),
         SpecError, "guard of table 't' contains the quantified formula", "quantified table guard"),
    case(lambda: flat([OneOfVar("t", (1, 4))], [Constraint("C", z3.Int("t") == 5, "m")]),
         SpecError, "uses OneOfVar 't' in t == 5; 5 is not one of its values",
         "integer literal not a value"),
    case(lambda: flat([OneOfVar("r", (0.1, 1))], [Constraint("C", z3.Real("r") != 0.2, "m")]),
         SpecError, "uses OneOfVar 'r' in .*; 1/5 is not", "real literal not a value"),
    case(lambda: flat([OneOfVar("t", (1, 4))], [Constraint("C", z3.Int("t") == 5.0, "m")]),
         SpecError, r"in ToReal\(t\) == 5; 5 is not one of its values",
         "real literal on an integer OneOfVar"),
    case(lambda: flat([OneOfVar("t", (1, 4))], [Constraint("C", z3.Distinct(z3.Int("t"), 5, 4),
                                                           "m")]),
         SpecError, r"in Distinct\(t, 5, 4\); 5 is not one of its values", "Distinct of three"),
    case(lambda: flat(bits("x"), [Constraint("C", z3.Distinct(S("x"), z3.StringVal("0"),
                                                              z3.StringVal("2"), z3.StringVal("3")),
                                             "m")]),
         SpecError, "'2', '3' are not among its values", "Distinct of four"),
]


@pytest.mark.parametrize("build, error, match", SPEC_ERRORS)
def test_spec_error(build, error, match):
    with pytest.raises(error, match=match):
        build()


# Specs that the spec's checks accept


@pytest.mark.parametrize("formula", [
    Has(SET("s"), "a"), S("s") == "a%b", S("s") != "a", "a" == S("s"), In(S("s"), ["a", "a%b"]),
])
def test_someof_in_has_or_its_text_in_equality_with_a_literal(formula):
    someof_formula(formula)


def test_numeric_someof_and_bool_variables_in_formulas():
    variables = [NumericVar("n", "int"), NumericVar("t", "real"), SomeOfVar("s", ("a", "b")),
                 BoolVar("b")]
    formula = Implies(Has(SET("s"), "a"), And(z3.Int("n") > 2, z3.Real("t") <= 0.5))
    guard = z3.Bool("b")
    pipeline = [Stage("S", ["b"]), When(guard, [Stage("T", ["n", "t", "s"])])]
    spec(variables, pipeline, [Constraint("C", formula, "message"),
                               Constraint("D", Implies(guard, Has(SET("s"), "b")), "message")])


def test_stage_without_variables():
    # A stage that only waits for the user's confirmation
    spec(bits("x"), [Stage("S", ["x"]), Stage("Confirm", [], "require-confirm")])


def test_guard_may_use_variable_of_another_branch():
    # Whether y has a value when the guard is reached needs the solver; the spec accepts it
    pipeline = [
        Stage("Mode", ["x"]),
        Choice([When(S("x") == "0", [Stage("A", ["y"])]),
                When(S("x") == "1", [Stage("B", ["z"])])]),
        When(S("y") == "1", [Stage("C", ["w"])]),
    ]
    spec(bits("x", "y", "z", "w"), pipeline)


def test_spec_lookup_and_identity():
    s = flat(bits("x"))
    assert s.variable("x").values == ("0", "1")
    with pytest.raises(KeyError, match="no variable named 'y'"):
        s.variable("y")
    other = flat([OneOfVar("x", ("a", "b"))])
    assert s != other and s == s and len({s, other}) == 2


# Small specs


def lazy_stop_spec(stage_names):
    """Return the spec with C1: x=1 -> (v=1 -> u=1) and C2: w=1 -> (v=1 and u=2).

    After x=1, the choice w=1 has no completion, although every single value of v and u is
    still possible.
    """
    variables = bits("x", "v", "w") + [OneOfVar("u", ("1", "2"))]
    x, v, u, w = (S(name) for name in "xvuw")
    constraints = [
        Constraint("C1", Implies(x == "1", Implies(v == "1", u == "1")), "C1"),
        Constraint("C2", Implies(w == "1", And(v == "1", u == "2")), "C2"),
    ]
    pipeline = [Stage(f"S{i}", list(names)) for i, names in enumerate(stage_names)]
    return Spec(variables, constraints, (), pipeline)


def test_lazy_stop_spec():
    one = lazy_stop_spec(["xvuw"])
    assert [stage.variables for stage in stages(one.pipeline)] == [("x", "v", "u", "w")]
    assert variables_before(one.pipeline, "S0") == ()
    assert [formula_variables(c.formula) for c in one.constraints] == \
        [{"x", "v", "u"}, {"w", "v", "u"}]
    two = lazy_stop_spec(["x", "vuw"])
    assert [stage.name for stage in stages(two.pipeline)] == ["S0", "S1"]
    assert variables_before(two.pipeline, "S1") == ("x",)
    assert path_condition(two.pipeline, "S1").eq(z3.BoolVal(True))


def test_valley_spec():
    """Stages {x}, {z}, {y}; C1: x=1 -> y=1, C2: y=1 -> z=0."""
    s = spec(
        bits("x", "z", "y"),
        [Stage("S0", ["x"]), Stage("S1", ["z"]), Stage("S2", ["y"])],
        [Constraint("C1", Implies(S("x") == "1", S("y") == "1"), "C1"),
         Constraint("C2", Implies(S("y") == "1", S("z") == "0"), "C2")],
    )
    assert variables_before(s.pipeline, "S2") == ("x", "z")


def test_option_lists_as_tables():
    """Option lists that depend on another variable are tables of allowed pairs."""
    # The options of d depend on p: p=1 allows [a], p=0 allows [a, b]
    by_p = Table("d by p", ("p", "d"), (("0", "a"), ("0", "b"), ("1", "a")), provenance="test")
    # The options of y depend on p2: a -> [1], b -> [2], c -> [1, 2]
    by_p2 = Table("y by p2", ("p2", "y"), (("a", "1"), ("b", "2"), ("c", "1"), ("c", "2")),
                  provenance="test")
    s = spec(
        bits("p", "w", "q", "r") + [OneOfVar("d", ("a", "b")), OneOfVar("p2", ("a", "b", "c")),
                                    OneOfVar("y", ("1", "2"))],
        [Stage("S0", ["p", "p2", "q", "r"]), Stage("S1", ["w", "d", "y"])],
        [Constraint("C", Implies(S("w") == "1", S("d") == "b"), "C"),
         Constraint("C1", Implies(S("p2") == "b", S("y") == "2"), "C1"),
         Constraint("C2", Implies(S("q") == "1", S("p2") != "c"), "C2")],
        [by_p, by_p2],
    )
    assert [t.name for t in s.tables] == ["d by p", "y by p2"]


# Pipelines and the theory


def physics_spec():
    """Return a spec of a model setup with a When, a Choice and a nested Choice.

    The formulas use the declarations directly, since each is its own z3 constant.
    """
    physics = OneOfVar("physics", ("simple", "complex"))
    closure = OneOfVar("closure", ("constant", "linear"))
    scheme = OneOfVar("scheme", ("rk2", "rk4", "implicit"))
    coupling = OneOfVar("coupling", ("none", "weak", "strong"), default="none")
    features = SomeOfVar("features", ("logging", "profiling"), default=frozenset())
    variables = [
        physics, closure, scheme, NumericVar("substeps", "int", 1, None, default=4),
        OneOfVar("filter", ("none", "damped")), NumericVar("courant", "real", 0, 1),
        coupling, features, ExternalVar("output_path"),
    ]
    pipeline = [
        Stage("Physics", ["physics"]),
        Choice([
            When(physics == "simple", [Stage("Closure", ["closure"])]),
            When(physics == "complex", [
                Stage("Scheme", ["scheme"]),
                Choice([
                    When(In(scheme, ["rk2", "rk4"]), [
                        Stage("Substeps", ["substeps"], "skip-if-implied"),
                    ]),
                    When(scheme == "implicit", [Stage("Filter", ["filter"])]),
                ]),
                Stage("Courant", ["courant"]),
            ]),
        ]),
        When(physics == "complex", [Stage("Coupling", ["coupling"])]),
        Stage("Output", ["features", "output_path"], {"skip-if-implied", "require-confirm"}),
    ]
    constraints = [
        Constraint("linear closure needs no coupling",
                   Implies(closure == "linear", coupling == "none"),
                   "A linear closure is not coupled."),
        Constraint("profiling needs logging",
                   Implies(Has(features, "profiling"), Has(features, "logging")),
                   "Profiling writes to the log."),
    ]
    tables = [
        Table("couplings", ("scheme", "coupling"),
              (("rk2", "none"), ("rk2", "weak"), ("rk4", "weak"), ("rk4", "strong"),
               ("implicit", "none")),
              guard=physics == "complex", provenance="model documentation"),
    ]
    return Spec(variables, constraints, tables, pipeline)


def test_flattened_order_and_policies():
    order = stages(physics_spec().pipeline)
    assert [stage.name for stage in order] == [
        "Physics", "Closure", "Scheme", "Substeps", "Filter", "Courant",
        "Coupling", "Output",
    ]
    policies = {stage.name: stage.policy for stage in order}
    assert policies["Substeps"] == {"skip-if-implied"}
    assert policies["Output"] == {"skip-if-implied", "require-confirm"}
    assert policies["Physics"] == frozenset()


def test_path_conditions():
    s = physics_spec()
    physics, scheme = S("physics"), S("scheme")
    complex_ = physics == "complex"
    expected = {
        "Physics": z3.BoolVal(True),
        "Closure": physics == "simple",
        "Scheme": complex_,
        "Substeps": And(complex_, Or(scheme == "rk2", scheme == "rk4")),
        "Filter": And(complex_, scheme == "implicit"),
        "Courant": complex_,
        "Coupling": complex_,
        "Output": z3.BoolVal(True),
    }
    for name, condition in expected.items():
        assert path_condition(s.pipeline, name).eq(condition), name
    with pytest.raises(KeyError, match="no stage named 'Plot'"):
        path_condition(s.pipeline, "Plot")


def test_variables_before():
    s = physics_spec()
    assert variables_before(s.pipeline, "Physics") == ()
    assert variables_before(s.pipeline, "Scheme") == ("physics", "closure")
    assert variables_before(s.pipeline, "Filter") == (
        "physics", "closure", "scheme", "substeps")
    assert variables_before(s.pipeline, "Output") == (
        "physics", "closure", "scheme", "substeps", "filter", "courant",
        "coupling")
    with pytest.raises(KeyError, match="no stage named 'Plot'"):
        variables_before(s.pipeline, "Plot")


def test_assertions_of_physics_spec():
    s = physics_spec()
    assertions = s.assertions()
    assert [(a.kind, a.name) for a in assertions] == [
        ("constraint", "linear closure needs no coupling"),
        ("constraint", "profiling needs logging"),
        ("domain", "physics"), ("domain", "closure"), ("domain", "scheme"),
        ("domain", "filter"), ("domain", "coupling"), ("domain", "features"),
        ("bounds", "substeps"), ("bounds", "courant"),
        ("table", "couplings"),
    ]
    by_name = {a.name: a.formula for a in assertions}
    physics, scheme, coupling = S("physics"), S("scheme"), S("coupling")
    courant = z3.Real("courant")
    assert by_name["physics"].eq(Or(physics == "simple", physics == "complex"))
    assert by_name["substeps"].eq(z3.Int("substeps") >= 1)
    assert by_name["courant"].eq(And(courant >= 0, courant <= 1))
    rows = [And(scheme == i, coupling == p) for i, p in (
        ("rk2", "none"), ("rk2", "weak"), ("rk4", "weak"), ("rk4", "strong"), ("implicit", "none"))]
    assert by_name["couplings"].eq(Implies(physics == "complex", Or(rows)))
    assert by_name["profiling needs logging"].eq(s.constraints[1].formula)


def test_assertions_of_set_and_bool_tables():
    tables = [Table("t", ("s", "b"), ((frozenset({"a"}), True), (frozenset(), False))),
              Table("empty", ("b",), ())]
    s = flat([SomeOfVar("s", ("a", "b", "c")), BoolVar("b")], tables=tables)
    domain, t, empty = s.assertions()
    has_a, has_b, has_c = (Has(SET("s"), v) for v in ("a", "b", "c"))
    b = z3.Bool("b")
    assert t == Assertion("table", "t", Or(And(And(has_a, Not(has_b), Not(has_c)), b),
                                           And(And(Not(has_a), Not(has_b), Not(has_c)), Not(b))))
    assert empty.formula.eq(z3.BoolVal(False)) and domain.kind == "domain"


def test_assertions_are_normalized():
    text, s, x = S("s"), SET("s"), S("x")
    sp = flat([SomeOfVar("s", ("a", "b"), separator="%"), OneOfVar("x", ("0", "1"))],
              [Constraint("C", Implies(x == "1", text == "b%a"), "message")],
              [Table("t", ("x",), (("0",),), guard=text == "a")])
    by_name = {a.name: a.formula for a in sp.assertions()}
    assert by_name["C"].eq(Implies(x == "1", And(Has(s, "a"), Has(s, "b"))))
    assert by_name["t"].eq(Implies(And(Has(s, "a"), Not(Has(s, "b"))), Or(And(x == "0"))))


def test_assertions_that_share_subterms_are_normalized():
    """A formula is normalized whether or not the formulas before it, which share subterms
    with it, have a SomeOfVar's text. A table guard that is a constraint's formula is checked
    and normalized with it."""
    text, s, x, y = S("s"), SET("s"), S("x"), S("y")
    shared, with_text = And(x == "1", y == "0"), Implies(x == "0", text == "a")
    sp = flat([SomeOfVar("s", ("a", "b"), separator="%")] + bits("x", "y"),
              [Constraint("plain", shared, "m"),
               Constraint("text after plain", Or(shared, text == "b"), "m"),
               Constraint("text", with_text, "m"),
               Constraint("text after text", Or(with_text, y == "1"), "m")],
              [Table("t", ("y",), (("0",),), guard=shared)])
    a, b = And(Has(s, "a"), Not(Has(s, "b"))), And(Not(Has(s, "a")), Has(s, "b"))
    by_name = {a.name: a.formula for a in sp.assertions()}
    assert by_name["plain"].eq(shared)
    assert by_name["t"].eq(Implies(shared, Or(And(y == "0"))))
    assert by_name["text after plain"].eq(Or(shared, b))
    assert by_name["text"].eq(Implies(x == "0", a))
    assert by_name["text after text"].eq(Or(Implies(x == "0", a), y == "1"))


# The text of a SomeOfVar


def joined_spec():
    """Return a spec with a SomeOfVar s of values a, b, c, separator "%", and a OneOfVar x."""
    return flat([SomeOfVar("s", ("a", "b", "c"), separator="%"), OneOfVar("x", ("0", "1"))])


def test_normalize_compares_text_as_sets():
    sp, text, s = joined_spec(), S("s"), SET("s")
    a_and_b = And(Has(s, "a"), Has(s, "b"), Not(Has(s, "c")))
    assert sp.normalize(text == "b%a").eq(a_and_b)
    assert sp.normalize(text == "a%b").eq(a_and_b)
    assert sp.normalize("a%b" == text).eq(a_and_b)
    assert sp.normalize(text != "a%b").eq(Not(a_and_b))
    assert sp.normalize(text == "").eq(And(Not(Has(s, "a")), Not(Has(s, "b")), Not(Has(s, "c"))))
    assert sp.normalize(text == "a%d").eq(z3.BoolVal(False))
    # Other atoms are unchanged
    other = Implies(S("x") == "1", Has(s, "a"))
    assert sp.normalize(other).eq(other)


def test_text_of_numbers():
    """A SomeOfVar of integers, written as text with the separator ", "."""
    tiles = SomeOfVar("tiles", (1, 4, 16), separator=", ")
    sp = flat([tiles])
    text, k = S("tiles"), z3.Const("tiles", z3.SetSort(z3.IntSort()))
    assert sp.normalize(text == "16, 1").eq(And(Has(k, 1), Not(Has(k, 4)), Has(k, 16)))
    assert sp.normalize(text == "1, 5").eq(z3.BoolVal(False))
    with pytest.raises(SpecError, match="uses SomeOfVar 'tiles' in .*; '5' is not one of"):
        flat([tiles], [Constraint("C", text == "1, 5", "m")])
    with pytest.raises(SpecError, match="'5', '7' are not among its values"):
        flat([tiles], [Constraint("C", text == "1, 5, 7", "m")])
    # Each part is the text of a value exactly
    for other in ["1,4", " 1, 4", "1, +4", "1.0, 4", "1, 4/1"]:
        assert tiles.parse(other)[1], other


def test_word_only_external_var_and_text_without_separator():
    """A word-only ExternalVar takes a single word of letters, digits, underscores and slashes,
    also as its default. The value of a SomeOfVar without a separator has no text."""
    name = ExternalVar("name", word_only=True, default="grid_1/a")
    assert name.default == "grid_1/a" and name._value_problem("a b") is not None
    assert ExternalVar("path")._value_problem("a b") is None
    with pytest.raises(SpecError, match="'a b' is not a single word"):
        ExternalVar("name", word_only=True, default="a b")
    with pytest.raises(TypeError, match="True or False"):
        ExternalVar("name", word_only="yes")
    with pytest.raises(ValueError, match="has no separator"):
        SomeOfVar("s", ("a", "b")).parse("a")


def test_values_are_stored_as_declared():
    """A default equal to a declared value is stored as that value, e.g., 1.0 for 1."""
    r = OneOfVar("r", (1.0, 2.5), default=1)
    assert r.default == 1.0 and isinstance(r.default, float)
    q = SomeOfVar("q", (1.0, 2.5), default=[1])
    assert q.default == frozenset({1.0}) and all(isinstance(e, float) for e in q.default)


def test_one_of_var_class_follows_values():
    """The z3 class follows the values, also when dataclasses.replace changes them, and stays
    when Python copies a variable without values."""
    p = OneOfVar("p", ("a", "b"))
    n = dataclasses.replace(p, values=(1, 2))
    assert n.name == "p" and n.values == (1, 2) and n.sort() == z3.IntSort()
    assert z3.is_bool(n <= 3)
    back = dataclasses.replace(n, values=("c",))
    assert back.values == ("c",) and back.sort() == z3.StringSort()
    assert isinstance(OneOfVar.__new__(type(n)), type(n))


def test_a_copy_of_a_variable_is_the_variable():
    variables = [OneOfVar("p", ("a", "b"), default="a"), OneOfVar("t", (1, 4)),
                 SomeOfVar("s", ("u",)), NumericVar("n", "int"), BoolVar("b")]
    for v in variables:
        assert copy.copy(v) is v and copy.deepcopy(v) is v
    assert copy.deepcopy(variables)[0] is variables[0]


@pytest.mark.parametrize("value, holds", [((), True), (("a",), True), (("b", "a"), True),
                                          (("a", "d"), False), (("d",), False)])
def test_someof_domain_clause(value, holds):
    sp, s = joined_spec(), SET("s")
    domain = next(a.formula for a in sp.assertions() if a.name == "s")
    solver = z3.Solver()
    solver.add(domain, s == set_of(*value))
    assert (solver.check() == z3.sat) == holds
