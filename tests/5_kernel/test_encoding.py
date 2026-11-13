"""Tests for the encoding of a spec's theory: the rewrite rules, the indicators, the atoms kept
as written, and whether the theory and its encoding agree on random assignments."""

import itertools
import random
from dataclasses import FrozenInstanceError
from types import MappingProxyType

import pytest
import z3
from z3 import And, Implies, Not, Or

from ProConPy.kernel._encoding import encode
from ProConPy.kernel.spec import (
    BoolVar, Constraint, ExternalVar, Has, NumericVar, OneOfVar, SomeOfVar, Spec,
    Stage, Table, formula_variables,
)


def flat(variables, *formulas, tables=()):
    """Return a Spec with one constraint per formula and all variables in one stage."""
    constraints = [Constraint(f"c{i}", f, "") for i, f in enumerate(formulas)]
    return Spec(variables, constraints, tables, [Stage("S", [v.name for v in variables])])


def rewritten(encoding, name="c0"):
    """Return the rewritten formula of a constraint."""
    return next(a.formula for a in encoding.assertions if a.kind == "constraint" and a.name == name)


def ind(encoding, name, value):
    """Return the indicator of a value of a variable."""
    return encoding.indicators[(name, value)]


def holds(encoding, formula, assignment):
    """Return whether the formula holds in the encoding under a total assignment of its
    variables, or None if the assignment does not decide it."""
    solver = z3.Solver(ctx=encoding.ctx)
    solver.add(list(encoding.definitions))
    literals = assumptions(encoding, assignment)
    can_hold = solver.check(literals + [formula]) == z3.sat
    can_fail = solver.check(literals + [Not(formula)]) == z3.sat
    return can_hold if can_hold != can_fail else None


def assumptions(encoding, assignment):
    """Return the literals of an assignment in the encoding."""
    return [literal for name, value in assignment.items()
            for literal in encoding.literals(name, value)]


def z3_value(value):
    """Return a Python value as a z3 literal."""
    if isinstance(value, bool):
        return z3.BoolVal(value)
    if isinstance(value, str):
        return z3.StringVal(value)
    return z3.IntVal(value) if isinstance(value, int) else z3.RealVal(value)


def as_written(atom, assignment):
    """Return whether an atom holds when its variables are replaced by their values."""
    pairs = [(z3.Const(name, z3_value(value).sort()), z3_value(value))
             for name, value in assignment.items()]
    result = z3.simplify(z3.substitute(atom, *pairs))
    assert z3.is_true(result) or z3.is_false(result), result
    return z3.is_true(result)


def assert_truth_table(atom, domains, max_tuples=100_000):
    """Check that the encoded atom holds for the same values as the atom. domains lists each
    variable of the atom with the values to try."""
    encoding = encode(flat([v for v, _ in domains], atom), z3.Context(), max_tuples)
    formula = rewritten(encoding)
    for values in itertools.product(*(values for _, values in domains)):
        assignment = {v.name: value for (v, _), value in zip(domains, values)}
        assert holds(encoding, formula, assignment) == as_written(atom, assignment), assignment
    return encoding


@pytest.fixture
def xyz():
    return (OneOfVar("x", ("a", "ab", "12")), OneOfVar("y", ("ab", "b")),
            OneOfVar("z", ("p", "q")))


# The rewrite rules


def test_rule_indicator(xyz):
    x, y, z = xyz
    encoding = encode(flat(xyz, x == "ab", x != "12", z3.StringVal("b") == y), z3.Context())
    assert rewritten(encoding, "c0").eq(ind(encoding, "x", "ab"))
    assert rewritten(encoding, "c1").eq(Not(ind(encoding, "x", "12")))
    assert rewritten(encoding, "c2").eq(ind(encoding, "y", "b"))


def test_rule_element_indicator():
    s = SomeOfVar("s", ("u", "v", "t"), separator="%")
    encoding = encode(flat([s], Has(s, "u"), z3.String("s") == "v%u"), z3.Context())
    u, v, t = (ind(encoding, "s", e) for e in ("u", "v", "t"))
    assert rewritten(encoding, "c0").eq(u)
    # The spec writes the text comparison as Has tests, so it compares sets
    assert rewritten(encoding, "c1").eq(And(u, v, Not(t)))


@pytest.mark.parametrize("build", [
    lambda x, y, n, b: z3.PrefixOf("a", x),
    lambda x, y, n, b: z3.SuffixOf("b", y),
    lambda x, y, n, b: z3.Contains(x, y),
    lambda x, y, n, b: z3.Length(x) > 1,
    lambda x, y, n, b: x < y,
    lambda x, y, n, b: z3.InRe(x, z3.Concat(z3.Re("a"), z3.Star(z3.Re("b")))),
    lambda x, y, n, b: z3.IndexOf(x, y, 0) == 0,
    lambda x, y, n, b: x == y,
    lambda x, y, n, b: x != y,
    # StrToInt("a") is -1 in z3
    lambda x, y, n, b: z3.StrToInt(x) > n,
    lambda x, y, n, b: z3.If(b, x, z3.StringVal("b")) == y,
], ids=["PrefixOf", "SuffixOf", "Contains", "Length", "string <", "InRe", "IndexOf", "==", "!=",
        "StrToInt", "If"])
def test_rule_split_into_cases(xyz, build):
    """The encoded atom holds for the same values as the atom, and nothing is kept as written."""
    x, y, _ = xyz
    n, b = NumericVar("n", "int", 0, 20), BoolVar("b")
    atom = build(x, y, n, b)
    names = formula_variables(atom)
    domains = [(v, values) for v, values in
               [(x, x.values), (y, y.values), (n, (0, 1, 12, 15)), (b, (True, False))]
               if v.name in names]
    assert assert_truth_table(atom, domains).kept == ()


def test_rule_split_into_cases_formulas(xyz):
    x, y, z = xyz
    b = BoolVar("b")
    encoding = encode(flat([*xyz, b], x == y, Implies(z == "p", x != y), z3.Contains(x, y),
                           z3.Length(x) > 5, z3.If(b, z, z3.StringVal("q")) == "p"),
                      z3.Context())
    i = lambda name, value: ind(encoding, name, value)  # noqa: E731
    # "ab" is the only value that x and y share
    assert rewritten(encoding, "c0").eq(And(i("x", "ab"), i("y", "ab")))
    different = Or([And(i("x", a), i("y", b)) for a, b in itertools.product(x.values, y.values)
                    if a != b])
    assert rewritten(encoding, "c1").eq(Implies(i("z", "p"), different))
    # "ab" contains "ab" and "b"; "a" and "12" contain neither
    assert rewritten(encoding, "c2").eq(Or(And(i("x", "ab"), i("y", "ab")),
                                           And(i("x", "ab"), i("y", "b"))))
    assert z3.is_false(rewritten(encoding, "c3"))
    # What remains of a case may be a formula over the other variables
    assert rewritten(encoding, "c4").eq(And(i("z", "p"), encoding.constants["b"]))


def test_rule_split_into_cases_without_one_of_vars():
    """An atom without OneOfVars, such as n + m < 2, is only simplified."""
    n, m, b = NumericVar("n", "int"), NumericVar("m", "real", 0, 1), BoolVar("b")
    encoding = encode(flat([n, m, b], Implies(b, n + m < 2), z3.IntToStr(n) == "3",
                           z3.Contains(z3.IntToStr(n), "7")), z3.Context())
    assert rewritten(encoding).eq(Implies(b, z3.simplify(n + m < 2)).translate(encoding.ctx))
    # Simplifying can remove the strings of an atom over numbers
    assert rewritten(encoding, "c1").eq(n.translate(encoding.ctx) == 3)
    # If it does not, the atom is kept as written, without linking clauses
    assert [(k.name, k.reason) for k in encoding.kept] == [("c2", "strings remain")]
    assert len(encoding.definitions) == 0


def test_distinct_of_one_term(xyz):
    """A Distinct of one term holds, for a term of any sort."""
    x, b = xyz[0], BoolVar("b")
    assert_truth_table(z3.Distinct(x), [(x, x.values)], max_tuples=1)
    assert_truth_table(z3.Distinct(z3.Not(b)), [(b, (True, False))])


def test_rule_kept_as_written_with_linking_clauses(xyz):
    x, y, z = xyz
    atom = z3.Contains(x, y)
    spec = flat(xyz, Or(atom, z == "p"))
    encoding = encode(spec, z3.Context(), max_tuples=5)
    assert len(encoding.kept) == 1
    kept = encoding.kept[0]
    assert kept.atom.eq(atom) and (kept.kind, kept.name) == ("constraint", "c0")
    assert kept.reason == "more than 5 cases"
    ctx = encoding.ctx
    assert rewritten(encoding).eq(Or(atom.translate(ctx), ind(encoding, "z", "p")))
    # For each OneOfVar, the condition that at most one indicator is true, and the linking
    # clauses of x and y
    assert len(encoding.definitions) == 3 + 2
    text = z3.String("x", ctx)
    expected = And([Or([text == v for v in x.values])]
                   + [ind(encoding, "x", v) == (text == v) for v in x.values])
    assert any(d.eq(expected) for d in encoding.definitions)
    for values in itertools.product(x.values, y.values):
        assignment = {"x": values[0], "y": values[1]}
        assert holds(encoding, rewritten(encoding), {**assignment, "z": "q"}) == \
            as_written(atom, assignment)
    # An assertion is listed once for each atom it keeps. x == y and Contains(x, y) have 6
    # cases, the atoms over x alone have 3.
    n = NumericVar("n", "int")
    spec = flat([x, y, z, n], x == y, z3.PrefixOf("a", x), z3.StrToInt(x) > n,
                Or(z == "p", z3.Contains(x, y)), z3.Contains(x, y))
    encoding = encode(spec, z3.Context(), max_tuples=4)
    assert [(k.name, k.reason) for k in encoding.kept] == [
        ("c0", "more than 4 cases"), ("c3", "more than 4 cases"),
        ("c4", "more than 4 cases")]


def test_kept_as_written_reasons():
    x = OneOfVar("x", ("ab", "a"))
    n = NumericVar("n", "int", 0, 9)
    s = SomeOfVar("s", ("u", "v"))
    # z3 leaves division by zero open: 2/0 == 5 is neither true nor false after simplifying
    open_division = z3.Length(x) / 0 == 5
    spec = flat([x, n, s], open_division, z3.Contains(z3.Concat(x, z3.IntToStr(n)), "a1"),
                z3.If(Has(s, "u"), n, 0) > 3)
    encoding = encode(spec, z3.Context())
    reasons = {k.name: k.reason for k in encoding.kept}
    assert reasons == {"c0": "not decided by simplifying", "c1": "strings remain",
                       "c2": "Has inside another term"}
    # The condition that at most one indicator of x is true, and the linking clauses of x and s
    assert len(encoding.definitions) == 1 + 2
    # With the linking clauses of s, Has on the string of s agrees with the indicators of s
    for subset in (frozenset(), {"u"}, {"v"}, {"u", "v"}):
        for number in (0, 5):
            assignment = {"s": subset, "n": number}
            expected = ("u" in subset and number > 3)
            assert holds(encoding, rewritten(encoding, "c2"), assignment) == expected


# Indicators, assertions and the report


def test_indicators_of_a_one_of_var_are_exclusive():
    x, y = OneOfVar("x", ("a", "b", "c")), OneOfVar("y", ("c",))
    s = SomeOfVar("s", ("u", "v"))
    encoding = encode(flat([x, y, s], x == y), z3.Context())
    i = lambda name, value: ind(encoding, name, value)  # noqa: E731
    # For each OneOfVar, the condition that at most one indicator is true. The indicators of a
    # SomeOfVar need none.
    assert len(encoding.definitions) == 2
    assert encoding.definitions[0].eq(z3.AtMost(i("x", "a"), i("x", "b"), i("x", "c"), 1))
    assert set(encoding.indicators) == {
        ("x", "a"), ("x", "b"), ("x", "c"), ("y", "c"), ("s", "u"), ("s", "v")}
    # A OneOfVar has no constant of its own: its indicators are its whole encoding
    assert "x" not in encoding.constants
    # With the domain clauses, exactly one indicator of x holds
    solver = z3.Solver(ctx=encoding.ctx)
    solver.add(list(encoding.definitions))
    solver.add([a.formula for a in encoding.assertions if a.kind == "domain"])
    assert solver.check(i("x", "a"), i("x", "b")) == z3.unsat
    assert solver.check(Not(i("x", "a")), Not(i("x", "b")), Not(i("x", "c"))) == z3.unsat
    for value in x.values:
        assert solver.check(i("x", value)) == z3.sat


def test_assertions():
    x, s = OneOfVar("x", ("1", "2")), SomeOfVar("s", ("u", "v"))
    n, b = NumericVar("n", "int", 0, 5), BoolVar("b")
    table = Table("t", ("x", "b"), [("1", True), ("2", False)], guard=Has(s, "u"))
    spec = flat([x, s, n, b], Implies(x == "1", b), z3.StrToInt(x) < n, n > 1,
                tables=[table])
    encoding = encode(spec, z3.Context())
    assert [(a.kind, a.name) for a in encoding.assertions] == \
        [(a.kind, a.name) for a in spec.assertions()]
    # The domain clause of a SomeOfVar holds for every choice of its indicators
    domain = next(a.formula for a in encoding.assertions if (a.kind, a.name) == ("domain", "s"))
    assert z3.is_true(domain)


# Names, contexts and literals


def test_names_do_not_collide():
    x = OneOfVar("x", ("a", 'b"=c'))
    clash = BoolVar('!x="a"')
    other = OneOfVar("!y", ("a",))
    encoding = encode(flat([x, clash, other], Or(clash, x == "a")), z3.Context())
    names = [c.decl().name() for c in encoding.indicators.values()]
    assert all(name.startswith("!!") for name in names)
    assert len(set(names)) == len(names)
    assert encoding.indicators[("x", 'b"=c')].decl().name() == '!!x="b\\"=c"'
    assert encoding.constants['!x="a"'].decl().name() == '!x="a"'
    e = SomeOfVar("s", ("e",))
    spec = flat([e, OneOfVar("p", ("q",))], Has(e, "e"))
    encoding = encode(spec, z3.Context())
    assert encoding.indicators[("s", "e")].decl().name() == '!s has "e"'
    assert encoding.indicators[("p", "q")].decl().name() == '!p="q"'


def test_encoding_is_immutable_and_in_its_context(xyz):
    x, y, z = xyz
    n = NumericVar("n", "real")
    ctx = z3.Context()
    encoding = encode(flat([*xyz, n], z3.Contains(x, y), z3.StrToInt(x) > n), ctx,
                      max_tuples=1)
    assert encoding.ctx is ctx
    assert all(a.formula.ctx == ctx for a in encoding.assertions)
    assert all(d.ctx == ctx for d in encoding.definitions)
    assert all(c.ctx == ctx for c in encoding.constants.values())
    with pytest.raises(FrozenInstanceError):
        encoding.kept = ()
    assert isinstance(encoding.constants, MappingProxyType)
    assert isinstance(encoding.indicators, MappingProxyType)


def test_formulas_of_any_depth():
    """A formula thousands of connectives deep is rewritten without nested calls."""
    x = OneOfVar("x", ("a", "b"))
    formula = x == "b"
    for depth in range(3000):
        formula = Or(formula, x == "b") if depth % 2 else And(formula, x != "a")
    encoding = encode(flat([x], formula), z3.Context())
    assert holds(encoding, rewritten(encoding), {"x": "b"}) is True
    assert holds(encoding, rewritten(encoding), {"x": "a"}) is False


def test_number_values():
    tiles = OneOfVar("tiles", (1, 4, 16))
    ratio = OneOfVar("ratio", (0.1, 1, 2.5))
    cores = NumericVar("cores", "int", 0, 32)
    encoding = encode(flat([tiles, ratio, cores], tiles == 4, ratio != 1, tiles <= cores,
                           2 * ratio > cores), z3.Context())
    i = lambda name, value: ind(encoding, name, value)  # noqa: E731
    # Rule 1 with a number
    assert rewritten(encoding, "c0").eq(i("tiles", 4))
    assert rewritten(encoding, "c1").eq(Not(i("ratio", 1)))
    assert i("tiles", 4).decl().name() == "!tiles=4"
    assert i("ratio", 0.1).decl().name() == "!ratio=0.1"
    # Rule 3 puts numbers in: the encoded atoms hold for the same values as the atoms
    for value, number in itertools.product(tiles.values, (0, 3, 4, 20)):
        assert holds(encoding, rewritten(encoding, "c2"), {"tiles": value, "cores": number}) == \
            (value <= number)
    for value, number in itertools.product(ratio.values, (0, 2, 4)):
        assert holds(encoding, rewritten(encoding, "c3"), {"ratio": value, "cores": number}) == \
            (2 * value > number)
    assert encoding.kept == ()
    # Kept as written: the linking clauses use the variable's own type
    kept = encode(flat([tiles, cores], tiles <= cores), z3.Context(), max_tuples=1)
    t = tiles.translate(kept.ctx)
    assert any(d.eq(And(Or(t == 1, t == 4, t == 16), ind(kept, "tiles", 1) == (t == 1),
                        ind(kept, "tiles", 4) == (t == 4), ind(kept, "tiles", 16) == (t == 16)))
               for d in kept.definitions)
    for value in tiles.values:
        assert holds(kept, rewritten(kept), {"tiles": value, "cores": 4}) == (value <= 4)


def test_literals():
    x, s = OneOfVar("x", ("a", "b")), SomeOfVar("s", ("u", "v"))
    k = OneOfVar("k", (0.5, 4))
    n, r, b = NumericVar("n", "int"), NumericVar("r", "real"), BoolVar("b")
    path = ExternalVar("path")
    encoding = encode(flat([x, s, k, n, r, b, path], x == "a"), z3.Context())
    i = lambda name, value: ind(encoding, name, value)  # noqa: E731
    literals = assumptions(encoding, {"x": "b", "s": {"v"}, "k": 4, "n": 3, "r": 0.5,
                                      "b": False})
    expected = [i("x", "b"), Not(i("s", "u")), i("s", "v"), i("k", 4),
                encoding.constants["n"] == 3, encoding.constants["r"] == 0.5,
                Not(encoding.constants["b"])]
    assert len(literals) == len(expected)
    assert all(a.eq(e) for a, e in zip(literals, expected))
    assert encoding.literals("s", frozenset())[0].eq(Not(i("s", "u")))
    # One value of a SomeOfVar: the value is in the subset
    assert len(encoding.literals("s", "v")) == 1 and encoding.literals("s", "v")[0].eq(i("s", "v"))
    assert encoding.prefix == "!"
    # The bounds are part of the theory, not of the literal
    bounded = encode(flat([NumericVar("m", "int", 0, 5)], z3.BoolVal(True)), z3.Context())
    assert bounded.literals("m", 9)[0].eq(bounded.constants["m"] == 9)
    for name, value in (("x", "c"), ("s", {"w"}), ("s", "w"), ("k", True), ("k", "4"), ("k", 0.2),
                        ("n", 0.5), ("b", 1), ("path", "/tmp")):
        with pytest.raises(ValueError):
            encoding.literals(name, value)


# Equivalence of the theory and its encoding

def test_rewrite_of_a_formula_outside_the_theory(xyz):
    """A formula that is not an assertion, e.g., a guard, is rewritten by the same rules. An atom
    kept as written comes with the linking clauses of its variables, which the encoding may not
    have yet."""
    x, y, z = xyz
    encoding = encode(flat(xyz, z == "p"), z3.Context(), max_tuples=3)
    assert encoding.links == {}
    formula, links, kept = encoding.rewrite(And(x != "a", z3.PrefixOf("a", x)))
    assert links == {} and kept == () and formula.ctx == encoding.ctx
    for value in x.values:
        expected = value == "ab"
        assert holds(encoding, formula, {"x": value}) == expected
    formula, links, kept = encoding.rewrite(z3.Contains(x, y))
    assert set(links) == {"x", "y"}
    assert [(k.kind, k.reason) for k in kept] == [("formula", "more than 3 cases")]
    # With the linking clauses, the kept atom means what it says
    solver = z3.Solver(ctx=encoding.ctx)
    solver.add(list(encoding.definitions) + list(links.values()))
    for a, b in itertools.product(x.values, y.values):
        literals = assumptions(encoding, {"x": a, "y": b})
        assert (solver.check(literals + [formula]) == z3.sat) == (b in a)


STRINGS = ("a", "ab", "b", "ba", "1", "12")
NUMBERS = ("0", "1", "7", "12", "x")
SUBSET = ("u", "v", "t")
INTEGERS = (1, 2, 4, 8)


def random_spec(rng):
    """Return a random spec whose formulas use every rule of the encoding."""
    x = OneOfVar("x", rng.sample(STRINGS, rng.randint(2, 4)))
    y = OneOfVar("y", rng.sample(STRINGS, rng.randint(2, 4)))
    z = OneOfVar("z", rng.sample(NUMBERS, rng.randint(2, 4)))
    w = OneOfVar("w", ("p", "q"))
    k = OneOfVar("k", sorted(rng.sample(INTEGERS, rng.randint(2, 3))))
    s = SomeOfVar("s", SUBSET[:rng.randint(2, 3)], separator="%")
    n = NumericVar("n", "int", 0, 15)
    b = BoolVar("b")
    pick = rng.choice
    pools = [
        [lambda: x == pick(x.values), lambda: y != pick(y.values), lambda: w == "p",
         lambda: k == pick(k.values)],
        [lambda: x == y, lambda: x != y],
        [lambda: Has(s, pick(s.values)),
         lambda: z3.String("s") == "%".join(rng.sample(s.values, 2))],
        [lambda: z3.PrefixOf("a", x), lambda: z3.Contains(x, y), lambda: z3.Length(y) > 1,
         lambda: x < y, lambda: z3.InRe(x, z3.Star(z3.Union(z3.Re("a"), z3.Re("b")))),
         lambda: z3.SuffixOf(y, x)],
        [lambda: z3.StrToInt(z) > n, lambda: z3.Length(x) + n == 3,
         lambda: z3.If(b, x, y) == "ab", lambda: k <= n, lambda: 2 * k + n == 10],
        [lambda: n > rng.randint(0, 15), lambda: b, lambda: n < rng.randint(0, 15)],
        [lambda: z3.Contains(z3.Concat(z, z3.IntToStr(n)), "11"),
         lambda: z3.If(Has(s, "u"), n, 0) > 4],
    ]
    atoms = [pick(pool)() for pool in pools] + [pick(pick(pools))() for _ in range(5)]
    rng.shuffle(atoms)
    formulas = []
    while atoms:
        parts = [atoms.pop() for _ in range(min(len(atoms), rng.randint(1, 3)))]
        formulas.append(combine(rng, parts))
    rows = rng.sample(list(itertools.product(w.values, (True, False))), rng.randint(1, 3))
    table = Table("t", ("w", "b"), rows, guard=pick([None, x == pick(x.values), Has(s, "u")]))
    return flat([x, y, z, w, k, s, n, b], *formulas, tables=[table])


def combine(rng, parts):
    """Return a random Boolean combination of the parts."""
    while len(parts) > 1:
        a, b = parts.pop(), parts.pop()
        # Mostly Or and Implies, so that most theories are satisfiable
        parts.append(rng.choice([Or, Or, Implies, Implies, And, z3.Xor, lambda p, q: p == q,
                                 lambda p, q: z3.If(p, q, Not(q))])(a, b))
    return Not(parts[0]) if rng.random() < 0.2 else parts[0]


def random_assignment(rng, spec, total):
    """Return a random (partial or total) assignment of the spec's variables."""
    assignment = {}
    for variable in spec.variables:
        if isinstance(variable, OneOfVar):
            assignment[variable.name] = rng.choice(variable.values)
        elif isinstance(variable, SomeOfVar):
            assignment[variable.name] = frozenset(
                rng.sample(variable.values, rng.randint(0, len(variable.values))))
        elif isinstance(variable, NumericVar):
            assignment[variable.name] = rng.randint(-1, 16)
        else:
            assignment[variable.name] = rng.random() < 0.5
    return part(rng, assignment, total)


def model_assignment(rng, spec, model, total):
    """Return the values of a model of the theory as written, all or some of them."""
    assignment = {}
    for variable in spec.variables:
        value = model.eval(variable, model_completion=True)
        if isinstance(variable, OneOfVar):
            assignment[variable.name] = value.as_long() if variable.type == "int" else \
                value.as_string()
        elif isinstance(variable, SomeOfVar):
            assignment[variable.name] = frozenset(
                v for v in variable.values
                if z3.is_true(model.eval(Has(variable, v), model_completion=True)))
        elif isinstance(variable, NumericVar):
            assignment[variable.name] = value.as_long()
        else:
            assignment[variable.name] = z3.is_true(value)
    return part(rng, assignment, total)


def part(rng, assignment, total):
    """Return the assignment, or a random part of it."""
    if total:
        return assignment
    return {name: value for name, value in assignment.items() if rng.random() < 0.5}


def theory_check(spec, assignment, rng):
    """Return the result of checking the theory as written under an assignment, and a model.

    A SomeOfVar's value is given as a set.
    """
    solver = z3.Solver()
    solver.set("timeout", TIMEOUT_MS)
    solver.add([a.formula for a in spec.assertions()])
    for name, value in assignment.items():
        variable = spec.variable(name)
        if isinstance(variable, SomeOfVar):
            elements = z3.EmptySet(variable.sort().domain())
            for element in value:
                elements = z3.SetAdd(elements, z3.StringVal(element))
            value = elements
        solver.add(variable == value)
    result = solver.check()
    return result, solver.model() if result == z3.sat else None


def encoding_check(encoding, assignment):
    """Return the result of checking the encoding, with the assignment as assumptions."""
    solver = z3.Solver(ctx=encoding.ctx)
    solver.set("timeout", TIMEOUT_MS)
    solver.add(list(encoding.definitions))
    solver.add([a.formula for a in encoding.assertions])
    return solver.check(*assumptions(encoding, assignment))


#: The time limit of each check in the equivalence test, in milliseconds.
TIMEOUT_MS = 2000


@pytest.mark.slow
def test_theory_and_encoding_agree():
    """It takes about 20 s, so it runs only with --all. Half of the assignments come from a
    model of the theory, so that they are satisfiable, and half are random. Each spec is encoded
    twice: as usual, and with every atom that has more than one case kept as written. Checks
    where either side answers unknown are skipped and counted. A fresh solver is used for each
    check."""
    rng = random.Random(20261107)
    specs, per_spec = 20, 12
    generated = checks = 0
    results = {"sat": 0, "unsat": 0}
    # Skipped checks: the theory as written answered unknown, or only the encoding did
    unknown = {"theory": 0, "encoding": 0}
    done = 0
    while done < specs:
        spec = random_spec(rng)
        generated += 1
        result, model = theory_check(spec, {}, rng)
        if result != z3.sat:
            continue
        done += 1
        encodings = [encode(spec, z3.Context(), max_tuples) for max_tuples in (100_000, 1)]
        for i in range(per_spec):
            total = i % 4 < 2
            if i % 2 == 0:
                assignment = model_assignment(rng, spec, model, total)
            else:
                assignment = random_assignment(rng, spec, total)
            expected, _ = theory_check(spec, assignment, rng)
            for encoding in encodings:
                checks += 1
                result = encoding_check(encoding, assignment)
                if expected == z3.unknown:
                    unknown["theory"] += 1
                elif result == z3.unknown:
                    unknown["encoding"] += 1
                else:
                    results[str(result)] += 1
                    assert result == expected, (spec.assertions(), assignment, encoding.kept)
    print(f"\n{specs} specs ({generated} generated, the others unsatisfiable or unknown), "
          f"{specs * per_spec} assignments, {checks} checks: {results['sat']} sat, "
          f"{results['unsat']} unsat, skipped as unknown: {unknown}")
    assert min(results.values()) > checks // 5
    assert sum(unknown.values()) < checks // 10
