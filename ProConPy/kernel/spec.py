"""Declarations of a configuration problem.

A spec is plain data consisting of:
 - variables, each of one kind:
    - OneOfVar: takes exactly one value from a fixed list.
    - SomeOfVar: takes any subset of a fixed list, e.g., a set of optional features.
    - NumericVar: an integer or a real with optional bounds (its type is "int" or "real").
    - BoolVar: true or false.
    - ExternalVar: a free-form value, such as a path, that the solver does not see.
   A variable of any kind can declare a default value and a label, i.e., a descriptive name.
 - constraints, i.e., named formulas over the variables, each with an associated error message.
 - tables, i.e., named lists of value combinations that are allowed together.
 - a pipeline of stages, i.e., the order in which the user is asked about the variables.

Formulas are z3 Boolean expressions, and they mean what z3's semantics says, except for the one
case below. In a formula, a variable is written as a z3 constant with its name, and every
declaration except an ExternalVar is that constant, so declarations are used in formulas
directly:
 - a OneOfVar or SomeOfVar as a string constant, e.g., z3.String("solver"). The engine does
   not solve formulas over it as strings, but translates them into its own encoding first. A
   SomeOfVar's subset is written as its elements joined by "%".
 - a NumericVar as an integer or real constant, z3.Int(name) or z3.Real(name).
 - a BoolVar as a Boolean constant, z3.Bool(name), which is a formula by itself.
Any z3 operation may combine them: comparisons, arithmetic, string functions such as PrefixOf,
And, Or, Not, Implies and so on, e.g., z3.Implies(solver == "iterative", tolerance < 0.1) for
a OneOfVar solver and a NumericVar tolerance. Two helpers build formulas:
 - Has(s, value), which holds when the value is in the subset that SomeOfVar s takes. It is
   z3's own string test Contains(Concat("%", s, "%"), "%value%").
 - In(x, values), which holds when variable x takes one of the values. It is short for the
   Or of the equalities.

The one case: an equality of a SomeOfVar with a joined literal compares sets, not text, so
s == "b%a" holds when the subset is {a, b}, whatever the order. Spec.normalize(formula) gives a
formula this meaning by writing each such equality as Has literals, and whatever evaluates a
formula of the spec, such as a guard, evaluates its normalized form.

The spec defines the theory (Phi), i.e., the named formulas that every configuration must
satisfy. Spec.assertions() returns them. The theory consists of:
 - the constraints, normalized.
 - a domain clause for each OneOfVar: it takes one of its values.
 - a domain clause for each SomeOfVar: its text is values joined by "%".
 - the bounds of each NumericVar that has them.
 - each table, as "if the guard holds, the values of the columns form one of the rows".

A pipeline is a list of nodes that are visited in order. There are three node types:
 - Stage(name, variables, policy): a group of variables that the user sets together. This is
   the only node type that holds variables.
 - When(guard, pipeline): a pipeline that is entered when its guard holds and skipped
   otherwise.
 - Choice(whens): a group of at least two Whens, exactly one of which holds. A Choice is
   visited like the list of its Whens. What it adds is a check: the guards of its Whens must
   exclude each other and cover all cases.
Since When and Choice contain pipelines, a pipeline is a tree whose leaves are stages. In
grammar form:

    pipeline ::= [ (stage | when | choice), ... ]
    stage    ::= Stage(name, variables, policy)
    when     ::= When(guard, pipeline)
    choice   ::= Choice([when, when, ...])

The flattened order lists the stages as they appear in the pipeline, descending into Whens in
the order written. The path condition of a stage is the conjunction of the guards of the Whens
above it.

The policy of a stage is a set of zero or more of these words (see session):
 - require-confirm: the stage stays active until the user confirms it.
 - apply-defaults: when the stage becomes active, its variables get their default values, if
   those values are valid.
 - skip-if-implied: when each of the stage's remaining variables has exactly one valid value,
   the variables get those values and the stage completes without stopping.

Each declaration checks itself when it is created:
 - OneOfVar and SomeOfVar list at least one value, and each value once. A value of a SomeOfVar
   is not empty and contains no "%".
 - a default is a value of its variable.
 - a Choice has at least two Whens, a When contains at least one node, and a policy uses only
   the three words above.
 - every row of a table has one value per column.
A Spec then checks how the declarations fit together:
 - variable, stage, constraint and table names are unique.
 - every variable that a stage, guard, constraint or table uses is declared.
 - in a formula, each variable is a constant of the sort of its kind, and the formula uses
   only z3's own functions.
 - a SomeOfVar's constant appears only in Has or in an equality with a joined literal, Has is
   applied only to a SomeOfVar, and no formula or table uses an ExternalVar.
 - stages do not share variables.
 - a guard is quantifier-free, so that it can be decided once its variables have values.
 - a guard uses only variables of stages that come, in the flattened order, before every
   stage of the node it guards. The guards of the Whens in a Choice use only variables of
   stages before the Choice.
 - every value in a table is a value of the variable of its column, and every literal that
   a OneOfVar or SomeOfVar is compared with, or that Has tests, consists of its values.
Checks that need a solver, e.g., if the guards of a Choice cover all cases, are done by the
session.
"""

from __future__ import annotations

import math
from dataclasses import FrozenInstanceError, dataclass, field
from types import MappingProxyType

import z3


class SpecError(ValueError):
    """An error in the declarations of a spec."""


# Variables


@dataclass(eq=False)
class Var:
    """The common part of all variable kinds: a name, a default value and a label.

    A variable cannot be changed after it is created. Every kind except ExternalVar is the z3
    constant with its name, so a variable is used in formulas directly.
    """

    name: str
    default: object = field(default=None, kw_only=True)
    label: str | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise TypeError(f"A variable name must be a non-empty string, not {self.name!r}.")
        if self.label is not None and not isinstance(self.label, str):
            raise TypeError(f"The label of {self._describe()} must be a string.")
        self._check_kind()
        if self.default is not None:
            problem = self._value_problem(self.default)
            if problem:
                raise SpecError(f"The default of {self._describe()} is invalid: {problem}.")
        self._bind()
        object.__setattr__(self, "_frozen", True)

    def __setattr__(self, key, value):
        # z3 sets "ast" to None when the constant is deleted
        if getattr(self, "_frozen", False) and key not in ("ast", "ctx"):
            raise FrozenInstanceError(f"cannot assign to field {key!r}")
        object.__setattr__(self, key, value)

    def _describe(self):
        """Return the kind and name of the variable, for messages."""
        return f"{type(self).__name__} {self.name!r}"

    def _check_kind(self):
        """Check and normalize the fields of this kind of variable."""

    def _value_problem(self, value):
        """Return why value is not a value of this variable, or None if it is one."""
        return None

    def _bind(self):
        """Make the variable its z3 constant, for the kinds that have one."""


class _Constant:
    """The z3 side of a variable: the variable is the z3 constant with its name and sort.

    So a variable can be used in formulas directly, e.g., solver == "iterative" builds a z3
    formula. Comparing two variables builds a formula too; in sets and dictionaries, two
    variables count as the same when their names and sorts agree, as for any z3 constants.
    """

    def _sort(self):
        """Return the z3 sort of the variable."""
        raise NotImplementedError

    def _bind(self):
        constant = z3.Const(self.name, self._sort())
        object.__setattr__(self, "ast", constant.as_ast())
        object.__setattr__(self, "ctx", constant.ctx)
        z3.Z3_inc_ref(self.ctx.ref(), self.ast)

    def __del__(self):
        # A variable whose checks failed has no constant to release
        if getattr(self, "ast", None) is not None:
            z3.AstRef.__del__(self)


def _as_frozenset(value):
    """Return a list, tuple or set as a frozenset, and any other value unchanged."""
    return frozenset(value) if isinstance(value, (list, tuple, set)) else value


def _check_values(variable, values):
    """Return values as a tuple of distinct strings, or raise for an empty or repeated list."""
    if isinstance(values, str):
        raise TypeError(f"The values of {variable._describe()} must be a list of strings.")
    values = tuple(values)
    if not values:
        raise SpecError(f"{variable._describe()} has no values.")
    for value in values:
        if not isinstance(value, str):
            raise TypeError(f"{variable._describe()} has a value that is not a string: {value!r}.")
    repeated = sorted({value for value in values if values.count(value) > 1})
    if repeated:
        raise SpecError(f"{variable._describe()} lists these values more than once: {repeated}.")
    return values


@dataclass(eq=False)
class OneOfVar(_Constant, Var, z3.SeqRef):
    """A variable that takes exactly one value from a fixed list. It is a z3 string constant."""

    values: tuple[str, ...]

    def _sort(self):
        return z3.StringSort()

    def _check_kind(self):
        object.__setattr__(self, "values", _check_values(self, self.values))

    def _value_problem(self, value):
        if value not in self.values:
            return f"{value!r} is not one of its values"
        return None


@dataclass(eq=False)
class SomeOfVar(_Constant, Var, z3.SeqRef):
    """A variable that takes any subset of a fixed list. It is a z3 string constant.

    Its value is a frozenset. In formulas, the subset is written as its elements joined by "%".
    """

    values: tuple[str, ...]

    def _sort(self):
        return z3.StringSort()

    def _check_kind(self):
        object.__setattr__(self, "values", _check_values(self, self.values))
        # Has finds an element between "%" separators
        bad = sorted(value for value in self.values if not value or "%" in value)
        if bad:
            raise SpecError(
                f"{self._describe()} has values that are empty or contain '%': {bad}."
            )
        object.__setattr__(self, "default", _as_frozenset(self.default))

    def _value_problem(self, value):
        if not isinstance(value, frozenset):
            return f"{value!r} is not a frozenset"
        unknown = sorted(element for element in value if element not in self.values)
        if unknown:
            return f"{unknown} are not among its values"
        return None


#: The types of a NumericVar.
NUMERIC_TYPES = ("int", "real")


def _number_problem(number_type, value):
    """Return why value is not a number of the given type, or None if it is one."""
    if number_type == "int":
        ok = isinstance(value, int) and not isinstance(value, bool)
    else:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        ok = ok and math.isfinite(value)
    if ok:
        return None
    return f"{value!r} is not {'an integer' if number_type == 'int' else 'a real number'}"


@dataclass(eq=False)
class NumericVar(_Constant, Var, z3.ArithRef):
    """An integer or real variable with optional bounds. It is a z3 integer or real constant.

    The field is named type, not kind, because z3 expressions have a method kind().
    """

    type: str
    lower: int | float | None = None
    upper: int | float | None = None

    def _sort(self):
        return z3.IntSort() if self.type == "int" else z3.RealSort()

    def _check_kind(self):
        if self.type not in NUMERIC_TYPES:
            raise SpecError(
                f"{self._describe()} has type {self.type!r}; expected one of {NUMERIC_TYPES}."
            )
        for side, bound in (("lower", self.lower), ("upper", self.upper)):
            if bound is not None and _number_problem(self.type, bound):
                raise SpecError(
                    f"The {side} bound of {self._describe()} is invalid: "
                    f"{_number_problem(self.type, bound)}."
                )
        if self.lower is not None and self.upper is not None and self.lower > self.upper:
            raise SpecError(
                f"{self._describe()} has lower bound {self.lower} above upper bound {self.upper}."
            )

    def _value_problem(self, value):
        problem = _number_problem(self.type, value)
        if problem:
            return problem
        if self.lower is not None and value < self.lower:
            return f"{value!r} is below the lower bound {self.lower}"
        if self.upper is not None and value > self.upper:
            return f"{value!r} is above the upper bound {self.upper}"
        return None


@dataclass(eq=False)
class BoolVar(_Constant, Var, z3.BoolRef):
    """A variable that is true or false. It is a z3 Boolean constant, so a formula by itself."""

    def _sort(self):
        return z3.BoolSort()

    def _value_problem(self, value):
        if not isinstance(value, bool):
            return f"{value!r} is not True or False"
        return None


@dataclass(eq=False)
class ExternalVar(Var):
    """A free-form value that the solver does not see, such as a path or a name.

    It is not a z3 constant and never appears in a formula.
    """


# Formulas


def _is_variable_constant(expr):
    """Return True if expr is an uninterpreted z3 constant, i.e., a variable.

    An example is z3.String("x").
    """
    return z3.is_const(expr) and expr.decl().kind() == z3.Z3_OP_UNINTERPRETED


def _check_expression(variable, where):
    """Raise TypeError if variable is not a z3 expression, e.g., a name given as a string."""
    if not z3.is_expr(variable):
        raise TypeError(
            f"{where} needs a z3 expression such as the variable itself, not {variable!r}."
        )


def Has(variable, value):
    """Return the formula that holds when the value is in the subset that a SomeOfVar takes.

    The subset is written as its elements joined by "%". The formula is z3's
    Contains(Concat("%", variable, "%"), "%value%"), i.e., the value is one of the elements.

    Parameters
    ----------
    variable : z3 string expression
        The SomeOfVar, which is its own z3 constant.
    value : str
        One of the values of the SomeOfVar. It is not empty and contains no "%".
    """
    _check_expression(variable, "Has")
    if not isinstance(value, str):
        raise TypeError(f"Has({variable}, ...) needs a string value, not {value!r}.")
    if not value or "%" in value:
        raise SpecError(f"Has({variable}, {value!r}): a value must not be empty or contain '%'.")
    separator = z3.StringVal("%")
    return z3.Contains(z3.Concat(separator, variable, separator), z3.StringVal(f"%{value}%"))


def _literal_problem(sort, value):
    """Return why value cannot be compared with a constant of the sort, or None if it can."""
    if sort == z3.StringSort():
        return None if isinstance(value, str) else f"{value!r} is not a string"
    return _number_problem("int" if sort == z3.IntSort() else "real", value)


def In(variable, values):
    """Return the formula that holds when the variable takes one of the values.

    The formula is the Or of the equalities, and false for an empty list.

    Parameters
    ----------
    variable : z3 string, integer or real expression
        The variable, which is its own z3 constant, or another expression of one of these sorts.
    values : sequence of str, int or float
        The values, of the type of the variable.
    """
    _check_expression(variable, "In")
    if isinstance(values, str):
        raise TypeError(f"In({variable}, ...) needs a list of values, not a string.")
    values = tuple(values)
    if variable.sort() not in (z3.StringSort(), z3.IntSort(), z3.RealSort()):
        raise TypeError(f"In needs a string, integer or real expression, not {variable}.")
    for value in values:
        problem = _literal_problem(variable.sort(), value)
        if problem:
            raise TypeError(f"In({variable}, ...) has an invalid value: {problem}.")
    if not values:
        return z3.BoolVal(False)
    return z3.Or([variable == value for value in values])


def _has_parts(expr):
    """Return (constant, value) if expr is a formula that Has builds, or None if it is not."""
    if not (z3.is_app(expr) and expr.decl().kind() == z3.Z3_OP_SEQ_CONTAINS):
        return None
    pattern = expr.arg(1)
    if not z3.is_string_value(pattern):
        return None
    text = pattern.as_string()
    value = text[1:-1]
    if len(text) < 3 or text[0] != "%" or text[-1] != "%" or "%" in value:
        return None
    # z3 nests the concatenation as Concat("%", Concat(constant, "%"))
    joined = expr.arg(0)
    if not (z3.is_app(joined) and joined.num_args() == 2):
        return None
    if not (z3.is_app(joined.arg(1)) and joined.arg(1).num_args() == 2):
        return None
    constant = joined.arg(1).arg(0)
    if not (_is_variable_constant(constant) and constant.sort() == z3.StringSort()):
        return None
    return (constant, value) if expr.eq(Has(constant, value)) else None


def _check_formula(value, where):
    """Raise TypeError if value is not a z3 Boolean expression."""
    if not z3.is_bool(value):
        raise TypeError(f"{where} must be a z3 Boolean expression, not {value!r}.")


def _formula_parts(formula):
    """Return the variables of a formula, the functions it declares, and where each variable is.

    Shared subterms are visited once. The result consists of:
     - the uninterpreted constants, i.e., the variables.
     - the applications of functions that the formula declares itself.
     - the parents of each constant, i.e., the terms that have the constant as an argument, as
       a mapping from the constant's id to a list of terms. A term that Has builds counts as
       the parent of its constant, and the walk does not enter it.
    """
    constants, functions, parents, seen, todo = [], [], {}, set(), [formula]
    while todo:
        expr = todo.pop()
        if expr.get_id() in seen:
            continue
        seen.add(expr.get_id())
        has = _has_parts(expr)
        if has:
            children = [has[0]]
        else:
            children = expr.children()
            if z3.is_app(expr) and expr.decl().kind() == z3.Z3_OP_UNINTERPRETED:
                (constants if expr.num_args() == 0 else functions).append(expr)
        for child in children:
            if _is_variable_constant(child):
                parents.setdefault(child.get_id(), []).append(expr)
            todo.append(child)
    return constants, functions, parents


def _quantified_part(formula):
    """Return the first quantified subformula of a formula, or None if it has none."""
    seen, todo = set(), [formula]
    while todo:
        expr = todo.pop()
        if expr.get_id() in seen:
            continue
        seen.add(expr.get_id())
        if z3.is_quantifier(expr):
            return expr
        todo.extend(expr.children())
    return None


def formula_variables(formula):
    """Return the names of the variables that a formula mentions, as a frozenset.

    Parameters
    ----------
    formula : z3 Boolean expression
        A formula whose constants are named after the variables.
    """
    constants, _, _ = _formula_parts(formula)
    return frozenset(const.decl().name() for const in constants)


def _subset_is(variable, elements):
    """Return the formula that the subset of a SomeOfVar is exactly the elements.

    The elements are in the subset and the other values are not. An element that is not a
    value makes the formula false.
    """
    if not set(elements) <= set(variable.values):
        return z3.BoolVal(False)
    return z3.And([Has(variable, value) if value in elements else z3.Not(Has(variable, value))
                   for value in variable.values])


def _compared_literal(atom, constant):
    """Return the literal of atom if it is constant == literal or constant != literal, else None.

    The two sides may come in either order.
    """
    if atom.decl().kind() not in (z3.Z3_OP_EQ, z3.Z3_OP_DISTINCT) or atom.num_args() != 2:
        return None
    left, right = atom.arg(0), atom.arg(1)
    other = right if left.eq(constant) else left
    return other.as_string() if z3.is_string_value(other) else None


# Constraints and tables


@dataclass(frozen=True)
class Constraint:
    """A named formula with an error message."""

    name: str
    formula: z3.BoolRef
    message: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise TypeError(f"A constraint name must be a non-empty string, not {self.name!r}.")
        _check_formula(self.formula, f"The formula of constraint {self.name!r}")
        if not isinstance(self.message, str):
            raise TypeError(f"The message of constraint {self.name!r} must be a string.")


@dataclass(frozen=True)
class Table:
    """A named list of allowed value combinations, with a guard and a source.

    When the guard holds (or there is no guard), the values of the columns form one of the
    rows. A SomeOfVar cell is a set of values, given as a frozenset, set, list or tuple. The
    provenance says where the rows come from.
    """

    name: str
    columns: tuple[str, ...]
    rows: tuple[tuple, ...]
    guard: z3.BoolRef | None = None
    provenance: str = ""

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise TypeError(f"A table name must be a non-empty string, not {self.name!r}.")
        columns = _names(self.columns, f"The columns of table {self.name!r}")
        if not columns:
            raise SpecError(f"Table {self.name!r} has no columns.")
        repeated = sorted({c for c in columns if columns.count(c) > 1})
        if repeated:
            raise SpecError(f"Table {self.name!r} lists these columns more than once: {repeated}.")
        # Rows become tuples and sets become frozensets, so that the table is hashable
        rows = tuple(tuple(_as_frozenset(v) for v in row) for row in self.rows)
        for i, row in enumerate(rows):
            if len(row) != len(columns):
                raise SpecError(
                    f"Table {self.name!r}, row {i}: {len(row)} values for {len(columns)} columns."
                )
        if self.guard is not None:
            _check_formula(self.guard, f"The guard of table {self.name!r}")
        if not isinstance(self.provenance, str):
            raise TypeError(f"The provenance of table {self.name!r} must be a string.")
        object.__setattr__(self, "columns", columns)
        object.__setattr__(self, "rows", rows)


def _names(names, where):
    """Return names as a tuple of strings, rejecting a single string."""
    if isinstance(names, str):
        raise TypeError(f"{where} must be a list of names, not the string {names!r}.")
    names = tuple(names)
    for name in names:
        if not isinstance(name, str) or not name:
            raise TypeError(f"{where} must be non-empty strings, not {name!r}.")
    return names


# Stage grammar


#: The words that a stage policy may contain.
POLICY_WORDS = frozenset({"require-confirm", "apply-defaults", "skip-if-implied"})


@dataclass(frozen=True)
class Stage:
    """A group of variables that the user sets together, with a policy."""

    name: str
    variables: tuple[str, ...]
    policy: frozenset[str] = frozenset()

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise TypeError(f"A stage name must be a non-empty string, not {self.name!r}.")
        variables = _names(self.variables, f"The variables of stage {self.name!r}")
        repeated = sorted({v for v in variables if variables.count(v) > 1})
        if repeated:
            raise SpecError(
                f"Stage {self.name!r} lists these variables more than once: {repeated}."
            )
        policy = self.policy
        policy = frozenset((policy,)) if isinstance(policy, str) else frozenset(policy)
        unknown = sorted(policy - POLICY_WORDS)
        if unknown:
            raise SpecError(
                f"Stage {self.name!r} has unknown policy words {unknown}; "
                f"expected words from {sorted(POLICY_WORDS)}."
            )
        object.__setattr__(self, "variables", variables)
        object.__setattr__(self, "policy", policy)


def _pipeline(nodes, where):
    """Return nodes as a non-empty tuple of Stage, When and Choice nodes."""
    if isinstance(nodes, (Stage, When, Choice)):
        raise TypeError(f"{where} must be a list of nodes, not a single node.")
    nodes = tuple(nodes)
    if not nodes:
        raise SpecError(f"{where} has no nodes.")
    for node in nodes:
        if not isinstance(node, (Stage, When, Choice)):
            raise TypeError(f"{where} contains {node!r}, which is not a Stage, When or Choice.")
    return nodes


@dataclass(frozen=True)
class When:
    """A pipeline that is entered when its guard holds and skipped otherwise."""

    guard: z3.BoolRef
    pipeline: tuple[Stage | When | Choice, ...]

    def __post_init__(self):
        _check_formula(self.guard, "The guard of a When")
        object.__setattr__(
            self, "pipeline", _pipeline(self.pipeline, f"The When with guard {self.guard}")
        )


@dataclass(frozen=True)
class Choice:
    """A group of at least two Whens, exactly one of which holds."""

    whens: tuple[When, ...]

    def __post_init__(self):
        whens = tuple(self.whens)
        for when in whens:
            if not isinstance(when, When):
                raise TypeError(f"A Choice contains {when!r}, which is not a When.")
        if len(whens) < 2:
            raise SpecError(f"A Choice needs at least two Whens, not {len(whens)}.")
        object.__setattr__(self, "whens", whens)


def _walk(pipeline, guards=()):
    """Yield (stage, guards above it) for each stage, in the flattened order."""
    for node in pipeline:
        if isinstance(node, Stage):
            yield node, guards
        elif isinstance(node, When):
            yield from _walk(node.pipeline, guards + (node.guard,))
        else:
            for when in node.whens:
                yield from _walk(when.pipeline, guards + (when.guard,))


def stages(pipeline):
    """Return the stages of a pipeline in the flattened order.

    The flattened order lists the stages as they appear in the pipeline, descending into
    Whens in the order written.

    Parameters
    ----------
    pipeline : sequence of Stage, When and Choice
        The pipeline.
    """
    return tuple(stage for stage, _ in _walk(pipeline))


def path_condition(pipeline, stage_name):
    """Return the conjunction of the guards of the Whens above a stage.

    For a stage that is not inside a When, this is z3.BoolVal(True). For a stage inside one
    When, it is that When's guard. The guards are as written; to evaluate the path condition,
    normalize it first (see Spec.normalize).

    Parameters
    ----------
    pipeline : sequence of Stage, When and Choice
        The pipeline.
    stage_name : str
        The name of the stage.
    """
    for stage, guards in _walk(pipeline):
        if stage.name == stage_name:
            if not guards:
                return z3.BoolVal(True)
            return guards[0] if len(guards) == 1 else z3.And(*guards)
    raise KeyError(f"The pipeline has no stage named {stage_name!r}.")


def variables_before(pipeline, stage_name):
    """Return the variables of the stages before a stage, in the flattened order.

    The session uses these to revert to a stage, and to decide what a query about a variable
    of the stage assumes.

    Parameters
    ----------
    pipeline : sequence of Stage, When and Choice
        The pipeline.
    stage_name : str
        The name of the stage.
    """
    before = []
    for stage in stages(pipeline):
        if stage.name == stage_name:
            return tuple(before)
        before.extend(stage.variables)
    raise KeyError(f"The pipeline has no stage named {stage_name!r}.")


# The whole specification


def _cell(variable, value):
    """Return the formula that a table cell states: the variable of its column takes the value."""
    if isinstance(variable, SomeOfVar):
        return _subset_is(variable, value)
    if isinstance(variable, BoolVar):
        return variable if value else z3.Not(variable)
    return variable == value


@dataclass(frozen=True)
class Assertion:
    """A named formula of the theory.

    The kind is "constraint", "domain", "bounds" or "table". The name is that of the
    constraint or table, or of the variable for a domain or bounds clause.
    """

    kind: str
    name: str
    formula: z3.BoolRef


@dataclass(frozen=True, eq=False)
class Spec:
    """Variables, constraints, tables and pipeline, checked when created.

    Two specs are equal only if they are the same object.
    """

    variables: tuple[Var, ...]
    constraints: tuple[Constraint, ...]
    tables: tuple[Table, ...]
    pipeline: tuple[Stage | When | Choice, ...]
    _by_name: MappingProxyType = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "variables", tuple(self.variables))
        object.__setattr__(self, "constraints", tuple(self.constraints))
        object.__setattr__(self, "tables", tuple(self.tables))
        object.__setattr__(self, "pipeline", _pipeline(self.pipeline, "The pipeline of a spec"))
        for kind, items in ((Var, self.variables), (Constraint, self.constraints),
                            (Table, self.tables)):
            for item in items:
                if not isinstance(item, kind):
                    raise TypeError(f"Expected a {kind.__name__}, not {item!r}.")
        by_name = {}
        for variable in self.variables:
            by_name.setdefault(variable.name, variable)
        object.__setattr__(self, "_by_name", MappingProxyType(by_name))
        self.validate()

    def variable(self, name):
        """Return the variable with the given name.

        Parameters
        ----------
        name : str
            The name of the variable.
        """
        try:
            return self._by_name[name]
        except KeyError:
            raise KeyError(f"The spec has no variable named {name!r}.") from None

    def assertions(self):
        """Return the theory (Phi) as a tuple of Assertions, built on each call.

        The tuple lists the constraints, then a domain clause for each OneOfVar and SomeOfVar,
        then a bounds clause for each NumericVar with a bound, then a formula for each table.
        Constraints and table guards are normalized (see normalize).
        """
        result = [Assertion("constraint", c.name, self.normalize(c.formula))
                  for c in self.constraints]
        for variable in self.variables:
            if isinstance(variable, OneOfVar):
                formula = In(variable, variable.values)
                result.append(Assertion("domain", variable.name, formula))
            elif isinstance(variable, SomeOfVar):
                # The empty text, or values separated by "%"
                value = z3.Union([z3.Re(v) for v in variable.values])
                more = z3.Star(z3.Concat(z3.Re("%"), value))
                joined = z3.Union(z3.Re(""), z3.Concat(value, more))
                formula = z3.InRe(variable, joined)
                result.append(Assertion("domain", variable.name, formula))
        for variable in self.variables:
            if isinstance(variable, NumericVar):
                bounds = []
                if variable.lower is not None:
                    bounds.append(variable >= variable.lower)
                if variable.upper is not None:
                    bounds.append(variable <= variable.upper)
                if bounds:
                    formula = bounds[0] if len(bounds) == 1 else z3.And(bounds)
                    result.append(Assertion("bounds", variable.name, formula))
        for table in self.tables:
            columns = [self._by_name[name] for name in table.columns]
            rows = [z3.And([_cell(variable, value) for variable, value in zip(columns, row)])
                    for row in table.rows]
            formula = z3.Or(rows) if rows else z3.BoolVal(False)
            if table.guard is not None:
                formula = z3.Implies(self.normalize(table.guard), formula)
            result.append(Assertion("table", table.name, formula))
        return tuple(result)

    def normalize(self, formula):
        """Return the formula with each equality of a SomeOfVar and a joined literal as sets.

        s == "b%a" becomes the And of Has(s, "a"), Has(s, "b") and Not(Has(s, v)) for the other
        values v, and s != "b%a" becomes its negation. A literal with an element that is not a
        value gives False. Everything else is unchanged.

        Parameters
        ----------
        formula : z3 Boolean expression
            A formula over the spec's variables, e.g., a constraint or a guard.
        """
        constants, _, parents = _formula_parts(formula)
        replacements = []
        for constant in constants:
            variable = self._by_name.get(constant.decl().name())
            if not isinstance(variable, SomeOfVar):
                continue
            for atom in parents.get(constant.get_id(), []):
                literal = _compared_literal(atom, constant)
                if literal is not None:
                    equal = _subset_is(variable, {e for e in literal.split("%") if e})
                    is_equality = atom.decl().kind() == z3.Z3_OP_EQ
                    replacements.append((atom, equal if is_equality else z3.Not(equal)))
        return z3.substitute(formula, *replacements) if replacements else formula

    def validate(self):
        """Check how the declarations fit together. Raise SpecError for the first problem.

        This method is called when the spec is created. The checks that need a solver are done
        by the session.
        """
        self._check_unique_names()
        order = stages(self.pipeline)
        stage_of = self._check_stages(order)
        self._check_guards(self.pipeline, 0, order, stage_of)
        for constraint in self.constraints:
            self._check_terms(constraint.formula, f"Constraint {constraint.name!r}")
        for table in self.tables:
            self._check_table(table)

    def _check_unique_names(self):
        """Raise SpecError if variables, stages, or constraints and tables share a name."""
        groups = (
            ("variable", [v.name for v in self.variables]),
            ("stage", [s.name for s in stages(self.pipeline)]),
            ("constraint or table", [c.name for c in self.constraints]
                                    + [t.name for t in self.tables]),
        )
        for what, names in groups:
            repeated = sorted({n for n in names if names.count(n) > 1})
            if repeated:
                raise SpecError(f"More than one {what} is named {repeated[0]!r}.")

    def _check_declared(self, names, where):
        """Raise SpecError if one of the names is not a declared variable."""
        for name in sorted(names):
            if name not in self._by_name:
                raise SpecError(f"{where} uses variable {name!r}, which is not declared.")

    def _check_terms(self, formula, where):
        """Raise SpecError unless the formula's constants and functions fit the declarations.

        The checks are:
         - each constant is a declared variable, not an ExternalVar.
         - each constant has the sort of its variable's kind.
         - a SomeOfVar's constant appears only in Has or in an equality with a literal, and
           Has applies only to a SomeOfVar.
         - a literal that a OneOfVar or SomeOfVar is compared with, or that Has tests, consists
           of the variable's values.
         - the formula declares no functions of its own.
        """
        constants, functions, parents = _formula_parts(formula)
        for const in sorted(constants, key=lambda c: (c.decl().name(), c.sort().name())):
            name = const.decl().name()
            self._check_declared((name,), where)
            variable = self._by_name[name]
            uses = sorted(parents.get(const.get_id(), []), key=str)
            if isinstance(variable, ExternalVar):
                atom = f" in {uses[0]}" if uses else ""
                raise SpecError(
                    f"{where} uses {variable._describe()}{atom}; an ExternalVar cannot appear "
                    f"in a formula."
                )
            expected = variable.sort().name()
            if const.sort().name() != expected:
                raise SpecError(
                    f"{where} uses {variable._describe()} as a {const.sort().name()} constant; "
                    f"expected a {expected} constant."
                )
            for parent in uses:
                has = _has_parts(parent)
                literal = _compared_literal(parent, const)
                if isinstance(variable, SomeOfVar):
                    if has is None and literal is None:
                        raise SpecError(
                            f"{where} uses {variable._describe()} in {parent}; a SomeOfVar can "
                            f"appear only in Has({name}, value) or in an equality with a "
                            f"literal, such as {name} == \"a%b\"."
                        )
                    elements = {has[1]} if has else {e for e in literal.split("%") if e}
                    unknown = sorted(elements - set(variable.values))
                    if unknown:
                        raise SpecError(
                            f"{where} uses {unknown} in {parent}, which are not values of "
                            f"{variable._describe()}."
                        )
                elif has:
                    raise SpecError(
                        f"{where} applies Has to {variable._describe()}; Has applies only to a "
                        f"SomeOfVar."
                    )
                elif isinstance(variable, OneOfVar) and literal is not None:
                    if literal not in variable.values:
                        raise SpecError(
                            f"{where} compares {variable._describe()} with {literal!r} in "
                            f"{parent}, which is not one of its values."
                        )
        for function in functions:
            raise SpecError(
                f"{where} applies the function {function.decl().name()!r}, which the formula "
                f"declares itself; formulas use only z3's own functions."
            )

    def _check_stages(self, order):
        """Check the variables of the stages. Return the flattened position of each one's stage."""
        stage_of = {}
        owner = {}
        for position, stage in enumerate(order):
            self._check_declared(stage.variables, f"Stage {stage.name!r}")
            for name in stage.variables:
                if name in owner:
                    raise SpecError(
                        f"Variable {name!r} is in two stages: {owner[name]!r} and {stage.name!r}."
                    )
                owner[name] = stage.name
                stage_of[name] = position
        return stage_of

    def _check_guards(self, pipeline, position, order, stage_of):
        """Check the guards in a pipeline whose first stage has the given flattened position.

        Return the flattened position of the first stage after the pipeline.
        """
        for node in pipeline:
            if isinstance(node, Stage):
                position += 1
            elif isinstance(node, When):
                self._check_guard(node.guard, position, "a When", order, stage_of)
                position = self._check_guards(node.pipeline, position, order, stage_of)
            else:
                # The guards of a Choice's Whens are bound by the Choice's first stage
                for when in node.whens:
                    self._check_guard(when.guard, position, "a Choice", order, stage_of)
                for when in node.whens:
                    position = self._check_guards(when.pipeline, position, order, stage_of)
        return position

    def _check_guard(self, guard, first, node, order, stage_of):
        """Raise SpecError unless the guard is quantifier-free, fits the declarations, and uses
        only variables of stages before position first.
        """
        where = f"The guard {guard} of {node}"
        quantified = _quantified_part(guard)
        if quantified is not None:
            raise SpecError(
                f"{where} contains the quantified formula {quantified}; a guard is "
                f"quantifier-free, so that the walk can decide it once its variables have values."
            )
        self._check_terms(guard, where)
        for name in sorted(formula_variables(guard)):
            if name not in stage_of:
                raise SpecError(f"{where} uses variable {name!r}, which is in no stage.")
            if stage_of[name] >= first:
                raise SpecError(
                    f"{where} uses variable {name!r} of stage {order[stage_of[name]].name!r}, "
                    f"which does not come before stage {order[first].name!r}, the first stage "
                    f"of {node}."
                )

    def _check_table(self, table):
        """Raise SpecError for undeclared or ExternalVar columns, a guard that does not fit the
        declarations, or values outside their variable's values.
        """
        where = f"Table {table.name!r}"
        self._check_declared(table.columns, where)
        for name in table.columns:
            if isinstance(self._by_name[name], ExternalVar):
                raise SpecError(
                    f"{where} has {self._by_name[name]._describe()} as a column; an ExternalVar "
                    f"cannot appear in a table."
                )
        if table.guard is not None:
            self._check_terms(table.guard, f"The guard of table {table.name!r}")
        columns = [self._by_name[name] for name in table.columns]
        for i, row in enumerate(table.rows):
            for variable, value in zip(columns, row):
                problem = variable._value_problem(value)
                if problem:
                    raise SpecError(
                        f"{where}, row {i}, column {variable.name!r}: {problem} "
                        f"({variable._describe()})."
                    )
