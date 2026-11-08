"""Tests for the declarations of a spec: variables, formulas, constraints, tables and pipelines."""

from fractions import Fraction

import pytest
import z3
from z3 import And, Implies, Not, Or

from ProConPy.kernel.spec import (
    Assertion, BoolVar, Choice, Constraint, ExternalVar, Has, In, NumericVar, OneOfVar, SomeOfVar,
    Spec, SpecError, Stage, Table, When, formula_variables, path_condition, stages,
    variables_before,
)

S = z3.String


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
    assert SomeOfVar("s", ("a",)).eq(S("s"))
    assert NumericVar("n", "int").eq(z3.Int("n"))
    assert NumericVar("t", "real").eq(z3.Real("t"))
    assert BoolVar("b").eq(z3.Bool("b"))
    # Comparing builds a formula, which prints with the variable's name
    assert str(x == "1") == 'x == "1"'
    assert (x == "1").eq(S("x") == "1")


def test_variables_in_sets_and_dictionaries():
    # As for z3 constants, the same name and sort count as the same
    a = OneOfVar("x", ("0", "1"))
    b = SomeOfVar("x", ("p",), label="another declaration")
    assert hash(a) == hash(b) and bool(a == b)
    assert not bool(a == OneOfVar("y", ("0", "1")))
    assert len({a, b, NumericVar("x", "int")}) == 2
    # ExternalVars are not z3 constants and compare like other objects
    p = ExternalVar("p")
    assert p == p and p != ExternalVar("p") and len({p, ExternalVar("p")}) == 2


def test_variable_kinds_store_their_fields():
    method = OneOfVar("method", ["direct", "iterative"], default="direct", label="Method")
    features = SomeOfVar("features", ["logging", "profiling"], default=["logging"])
    tolerance = NumericVar("tolerance", "real", 0, 1, default=1e-6)
    path = ExternalVar("path", default="/tmp/out")
    assert method.values == ("direct", "iterative") and method.label == "Method"
    assert features.default == frozenset({"logging"})
    assert (tolerance.type, tolerance.lower, tolerance.upper) == ("real", 0, 1)
    assert path.default == "/tmp/out" and path.label is None
    assert BoolVar("b").default is None and BoolVar("b", default=False).default is False
    with pytest.raises(AttributeError):
        method.values = ("direct",)


def test_has():
    formula = Has(S("features"), "logging")
    assert str(formula) == 'Contains(Concat("%", Concat(features, "%")), "%logging%")'
    assert formula_variables(formula) == {"features"}


@pytest.mark.parametrize("value, holds", [
    ("LT", True), ("CSO%LT", True), ("LT%CSO", True), ("LTX", False), ("MT%LTX", False),
    ("", False),
])
def test_has_is_membership_in_the_joined_text(value, holds):
    s = S("s")
    formula = z3.substitute(Has(s, "LT"), (s, z3.StringVal(value)))
    assert z3.is_true(z3.simplify(formula)) == holds


def test_in():
    x, n, t = S("x"), z3.Int("n"), z3.Real("t")
    assert In(x, ["a", "b"]).eq(Or(x == "a", x == "b"))
    assert In(n, (1, 2)).eq(Or(n == 1, n == 2))
    assert In(t, [0.5]).eq(Or(t == 0.5))
    assert In(x, []).eq(z3.BoolVal(False))


def test_formula_variables():
    x, y, n = S("x"), S("y"), z3.Int("n")
    formula = Or(x == y, Not(Has(S("s"), "a")), Implies(n < 3, And(x == "1", x != "2")))
    assert formula_variables(formula) == {"x", "y", "s", "n"}
    assert formula_variables(z3.BoolVal(True)) == frozenset()
    # A quantified constraint is accepted, and its bound variable is not a spec variable
    bound = z3.Const("e", z3.StringSort())
    quantified = z3.ForAll([bound], Implies(z3.Contains(bound, "%a%"), x == bound))
    assert formula_variables(quantified) == {"x"}
    flat(bits("x"), [Constraint("C", quantified, "message")])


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


def test_stage_policy():
    assert Stage("S", ["x"], "require-confirm").policy == {"require-confirm"}
    assert Stage("S", ["x"], ["apply-defaults", "skip-if-implied"]).policy == \
        {"apply-defaults", "skip-if-implied"}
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
    case(lambda: SomeOfVar("s", ("a", "")), SpecError, "empty or contain '%'", "empty element"),
    case(lambda: SomeOfVar("s", ("a", "b%c")), SpecError, "empty or contain '%'",
         "element with separator"),
    case(lambda: OneOfVar("x", ("a", "b"), default="c"), SpecError,
         "default of OneOfVar 'x' is invalid: 'c' is not one of", "OneOfVar default"),
    case(lambda: SomeOfVar("y", ("a", "b"), default=("a", "c")), SpecError,
         r"default of SomeOfVar 'y' is invalid: \['c'\] are not", "SomeOfVar default"),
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
    case(lambda: Has(S("s"), 1), TypeError, "needs a string value", "Has value not a string"),
    case(lambda: Has("s", "a"), TypeError, "z3 expression", "Has on a name"),
    case(lambda: Has("", "a"), TypeError, "z3 expression", "Has on an empty name"),
    case(lambda: Has(z3.Int("n"), "a"), z3.Z3Exception, "Non-sequence", "Has on an integer"),
    case(lambda: Has(S("s"), ""), SpecError, "must not be empty or contain '%'", "Has empty"),
    case(lambda: Has(S("s"), "a%b"), SpecError, "must not be empty or contain '%'",
         "Has with separator"),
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
    case(lambda: Table("t", ("x", "y"), (("0", "0"), ("1",))), SpecError,
         "Table 't', row 1: 1 values for 2 columns", "table row width"),
    case(lambda: Table("t", ("x", "x"), ()), SpecError, r"more than once: \['x'\]",
         "table repeated column"),
    case(lambda: Stage("S", ("x",), {"confirm"}), SpecError,
         r"unknown policy words \['confirm'\]", "unknown policy word"),
    case(lambda: Stage("S", ("x", "x")), SpecError,
         "Stage 'S' lists these variables more than once", "stage repeated variable"),
    case(lambda: Choice([When(S("x") == "1", [Stage("S", ())])]), SpecError,
         "at least two Whens, not 1", "choice with one When"),
    case(lambda: When(S("x") == "1", []), SpecError, "has no nodes", "When without nodes"),
    case(lambda: When(S("x"), [Stage("S", ())]), TypeError, "guard of a When",
         "guard not a formula"),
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
    """Return a flat spec with a SomeOfVar s, a OneOfVar x, and one constraint."""
    return flat([SomeOfVar("s", ("a", "b")), OneOfVar("x", ("a", "b"))],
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
    case(lambda: flat(bits("x"), [Constraint("C", Has(S("x"), "1"), "m")]), SpecError,
         "applies Has to OneOfVar 'x'; Has applies only to a", "Has on a OneOfVar"),
    *[case(lambda f=f: someof_formula(f), SpecError,
           f"Constraint 'C' uses SomeOfVar 's' in {atom}; a SomeOfVar can appear only in Has",
           f"SomeOfVar in {atom}")
      for f, atom in [
          (z3.Contains(S("s"), "a"), r'Contains\(s, "a"\)'),
          (S("s") == S("x"), "s == x"),
          (z3.Length(S("s")) > 1, r"Length\(s\)"),
          (Has(S("s") + "x", "a"), r'Concat\(s, "x"\)'),
      ]],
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
         "compares OneOfVar 'x' with '2' in x == \"2\", which is not one of its values",
         "OneOfVar literal not a value"),
    case(lambda: flat(bits("x"), [Constraint("C", S("x") != "yes", "m")]), SpecError,
         "compares OneOfVar 'x' with 'yes'", "OneOfVar != literal not a value"),
    case(lambda: flat(bits("x"), [Constraint("C", In(S("x"), ["0", "2"]), "m")]), SpecError,
         "compares OneOfVar 'x' with '2'", "In with a value not a value"),
    case(lambda: someof_formula(Has(S("s"), "zz")), SpecError,
         r"uses \['zz'\] in .*, which are not values of SomeOfVar 's'", "Has value not a value"),
    case(lambda: someof_formula(S("s") == "a%zz"), SpecError,
         r"uses \['zz'\] in s == \"a%zz\", which are not values", "joined literal not values"),
    case(lambda: flat([SomeOfVar("s", ("a", "b")), OneOfVar("x", ("0", "1"))],
                      tables=[Table("t", ("x",), (("0",),), guard=S("s") == "zz")]),
         SpecError, r"guard of table 't' uses \['zz'\]", "table guard literal not a value"),
    case(lambda: flat(bits("x"), tables=[Table("t", ("x", "q"), ())]), SpecError,
         "Table 't' uses variable 'q', which is not declared", "table column not declared"),
    case(lambda: flat(bits("x"), tables=[Table("t", ("x",), (("0",),), guard=S("q") == "1")]),
         SpecError, "guard of table 't' uses variable 'q'", "table guard variable not declared"),
    case(lambda: flat(bits("x"), tables=[Table("t", ("x",), (("0",), ("2",)))]), SpecError,
         "Table 't', row 1, column 'x': '2' is not one of its", "table value not a OneOfVar value"),
    case(lambda: flat([SomeOfVar("s", ("a", "b"))],
                      tables=[Table("t", ("s",), ((frozenset({"a", "c"}),),))]),
         SpecError, r"column 's': \['c'\] are not among its values", "table subset not a subset"),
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
         SpecError, "contains the quantified formula .*; a guard is quantifier-free",
         "quantified guard"),
]


@pytest.mark.parametrize("build, error, match", SPEC_ERRORS)
def test_spec_error(build, error, match):
    with pytest.raises(error, match=match):
        build()


# Specs that the spec's checks accept


@pytest.mark.parametrize("formula", [
    Has(S("s"), "a"), S("s") == "a%b", S("s") != "a", "a" == S("s"), In(S("s"), ["a", "a%b"]),
])
def test_someof_in_has_or_equality_with_a_literal(formula):
    someof_formula(formula)


def test_numeric_someof_and_bool_variables_in_formulas():
    variables = [NumericVar("n", "int"), NumericVar("t", "real"), SomeOfVar("s", ("a", "b")),
                 BoolVar("b")]
    formula = Implies(Has(S("s"), "a"), And(z3.Int("n") > 2, z3.Real("t") <= 0.5))
    guard = z3.Bool("b")
    pipeline = [Stage("S", ["b"]), When(guard, [Stage("T", ["n", "t", "s"])])]
    spec(variables, pipeline, [Constraint("C", formula, "message"),
                               Constraint("D", Implies(guard, Has(S("s"), "b")), "message")])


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


def solver_spec():
    """Return a spec of a linear solver setup with a When, a Choice and a nested Choice.

    The formulas use the declarations directly, since each is its own z3 constant.
    """
    method = OneOfVar("method", ("direct", "iterative"))
    factorization = OneOfVar("factorization", ("lu", "cholesky"))
    iteration = OneOfVar("iteration", ("cg", "gmres", "jacobi"))
    preconditioner = OneOfVar("preconditioner", ("none", "ilu", "amg"), default="none")
    features = SomeOfVar("features", ("logging", "profiling"), default=frozenset())
    variables = [
        method, factorization, iteration, NumericVar("restart", "int", 1, None, default=30),
        OneOfVar("smoother", ("none", "damped")), NumericVar("tolerance", "real", 0, 1),
        preconditioner, features, ExternalVar("output_path"),
    ]
    pipeline = [
        Stage("Method", ["method"]),
        Choice([
            When(method == "direct", [Stage("Factorization", ["factorization"])]),
            When(method == "iterative", [
                Stage("Iteration", ["iteration"]),
                Choice([
                    When(In(iteration, ["cg", "gmres"]), [
                        Stage("Krylov", ["restart"], "apply-defaults"),
                    ]),
                    When(iteration == "jacobi", [Stage("Smoother", ["smoother"])]),
                ]),
                Stage("Tolerance", ["tolerance"]),
            ]),
        ]),
        When(method == "iterative", [Stage("Preconditioner", ["preconditioner"])]),
        Stage("Output", ["features", "output_path"], {"apply-defaults", "require-confirm"}),
    ]
    constraints = [
        Constraint("cholesky needs no preconditioner",
                   Implies(factorization == "cholesky", preconditioner == "none"),
                   "A Cholesky factorization does not use a preconditioner."),
        Constraint("profiling needs logging",
                   Implies(Has(features, "profiling"), Has(features, "logging")),
                   "Profiling writes to the log."),
    ]
    tables = [
        Table("preconditioners", ("iteration", "preconditioner"),
              (("cg", "none"), ("cg", "ilu"), ("gmres", "ilu"), ("gmres", "amg"),
               ("jacobi", "none")),
              guard=method == "iterative", provenance="solver documentation"),
    ]
    return Spec(variables, constraints, tables, pipeline)


def test_flattened_order_and_policies():
    order = stages(solver_spec().pipeline)
    assert [stage.name for stage in order] == [
        "Method", "Factorization", "Iteration", "Krylov", "Smoother", "Tolerance",
        "Preconditioner", "Output",
    ]
    policies = {stage.name: stage.policy for stage in order}
    assert policies["Krylov"] == {"apply-defaults"}
    assert policies["Output"] == {"apply-defaults", "require-confirm"}
    assert policies["Method"] == frozenset()


def test_path_conditions():
    s = solver_spec()
    method, iteration = S("method"), S("iteration")
    iterative = method == "iterative"
    expected = {
        "Method": z3.BoolVal(True),
        "Factorization": method == "direct",
        "Iteration": iterative,
        "Krylov": And(iterative, Or(iteration == "cg", iteration == "gmres")),
        "Smoother": And(iterative, iteration == "jacobi"),
        "Tolerance": iterative,
        "Preconditioner": iterative,
        "Output": z3.BoolVal(True),
    }
    for name, condition in expected.items():
        assert path_condition(s.pipeline, name).eq(condition), name
    with pytest.raises(KeyError, match="no stage named 'Plot'"):
        path_condition(s.pipeline, "Plot")


def test_variables_before():
    s = solver_spec()
    assert variables_before(s.pipeline, "Method") == ()
    assert variables_before(s.pipeline, "Iteration") == ("method", "factorization")
    assert variables_before(s.pipeline, "Smoother") == (
        "method", "factorization", "iteration", "restart")
    assert variables_before(s.pipeline, "Output") == (
        "method", "factorization", "iteration", "restart", "smoother", "tolerance",
        "preconditioner")
    with pytest.raises(KeyError, match="no stage named 'Plot'"):
        variables_before(s.pipeline, "Plot")


def test_assertions_of_solver_spec():
    s = solver_spec()
    assertions = s.assertions()
    assert [(a.kind, a.name) for a in assertions] == [
        ("constraint", "cholesky needs no preconditioner"),
        ("constraint", "profiling needs logging"),
        ("domain", "method"), ("domain", "factorization"), ("domain", "iteration"),
        ("domain", "smoother"), ("domain", "preconditioner"), ("domain", "features"),
        ("bounds", "restart"), ("bounds", "tolerance"),
        ("table", "preconditioners"),
    ]
    by_name = {a.name: a.formula for a in assertions}
    method, iteration, preconditioner = S("method"), S("iteration"), S("preconditioner")
    tolerance = z3.Real("tolerance")
    assert by_name["method"].eq(Or(method == "direct", method == "iterative"))
    assert by_name["restart"].eq(z3.Int("restart") >= 1)
    assert by_name["tolerance"].eq(And(tolerance >= 0, tolerance <= 1))
    rows = [And(iteration == i, preconditioner == p) for i, p in (
        ("cg", "none"), ("cg", "ilu"), ("gmres", "ilu"), ("gmres", "amg"), ("jacobi", "none"))]
    assert by_name["preconditioners"].eq(Implies(method == "iterative", Or(rows)))
    assert by_name["profiling needs logging"].eq(s.constraints[1].formula)


def test_assertions_of_set_and_bool_tables():
    tables = [Table("t", ("s", "b"), ((frozenset({"a"}), True), (frozenset(), False))),
              Table("empty", ("b",), ())]
    s = flat([SomeOfVar("s", ("a", "b", "c")), BoolVar("b")], tables=tables)
    domain, t, empty = s.assertions()
    has_a, has_b, has_c, b = Has(S("s"), "a"), Has(S("s"), "b"), Has(S("s"), "c"), z3.Bool("b")
    assert t == Assertion("table", "t", Or(And(And(has_a, Not(has_b), Not(has_c)), b),
                                           And(And(Not(has_a), Not(has_b), Not(has_c)), Not(b))))
    assert empty.formula.eq(z3.BoolVal(False)) and domain.kind == "domain"


def test_assertions_are_normalized():
    s, x = S("s"), S("x")
    sp = flat([SomeOfVar("s", ("a", "b")), OneOfVar("x", ("0", "1"))],
              [Constraint("C", Implies(x == "1", s == "b%a"), "message")],
              [Table("t", ("x",), (("0",),), guard=s == "a")])
    by_name = {a.name: a.formula for a in sp.assertions()}
    assert by_name["C"].eq(Implies(x == "1", And(Has(s, "a"), Has(s, "b"))))
    assert by_name["t"].eq(Implies(And(Has(s, "a"), Not(Has(s, "b"))), Or(And(x == "0"))))


# Joined literals of a SomeOfVar


def joined_spec():
    """Return a spec with a SomeOfVar s of values a, b, c and a OneOfVar x."""
    return flat([SomeOfVar("s", ("a", "b", "c")), OneOfVar("x", ("0", "1"))])


def test_normalize_compares_joined_literals_as_sets():
    sp, s = joined_spec(), S("s")
    a_and_b = And(Has(s, "a"), Has(s, "b"), Not(Has(s, "c")))
    assert sp.normalize(s == "b%a").eq(a_and_b)
    assert sp.normalize("a%b" == s).eq(a_and_b)
    assert sp.normalize(s != "a%b").eq(Not(a_and_b))
    assert sp.normalize(s == "").eq(And(Not(Has(s, "a")), Not(Has(s, "b")), Not(Has(s, "c"))))
    assert sp.normalize(s == "a%d").eq(z3.BoolVal(False))
    # Other atoms are unchanged
    other = Implies(S("x") == "1", Has(s, "a"))
    assert sp.normalize(other).eq(other)


@pytest.mark.parametrize("text, holds", [("b%a", True), ("a%b", True), ("a", False),
                                         ("a%b%c", False)])
def test_normalized_equality_holds_for_every_order(text, holds):
    sp, s = joined_spec(), S("s")
    formula = z3.substitute(sp.normalize(s == "a%b"), (s, z3.StringVal(text)))
    assert z3.is_true(z3.simplify(formula)) == holds


@pytest.mark.parametrize("text, holds", [("", True), ("a", True), ("b%a", True),
                                         ("a%b%a", True), ("a%d", False), ("%a", False),
                                         ("a%", False), ("a%%b", False)])
def test_someof_domain_clause(text, holds):
    sp, s = joined_spec(), S("s")
    domain = next(a.formula for a in sp.assertions() if a.name == "s")
    assert z3.is_true(z3.simplify(z3.substitute(domain, (s, z3.StringVal(text))))) == holds
