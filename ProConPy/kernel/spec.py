"""Declarations of a configuration problem.

A spec is plain data consisting of:
 - variables, each of one kind:
    - OneOfVar: takes exactly one value from a fixed list of strings, integers or reals.
    - SomeOfVar: takes any subset of a fixed list of strings, integers or reals.
    - NumericVar: an integer or a real with optional bounds (its type is "int" or "real").
    - BoolVar: true or false.
    - ExternalVar: a free-form value, such as a path, that the solver does not see. It may be
      declared word-only, i.e., a single word of letters, digits, underscores and slashes.
   A variable of any kind can declare a default value and a label, i.e., a descriptive name.
 - constraints, i.e., named formulas over the variables, each with an associated error message.
 - tables, i.e., named lists of value combinations that are allowed together.
 - a pipeline of stages, i.e., the order in which the user is asked about the variables.

Formulas are z3 Boolean expressions, and they mean what z3's semantics says, except for the one
case below. In a formula, a variable is written as a z3 constant with its name, and every
declaration except an ExternalVar is that constant, so declarations are used in formulas
directly:
 - a OneOfVar as a constant of the type of its values: a string, an integer or a real.
 - a SomeOfVar as a z3 set constant of the type of its values.
 - a NumericVar as an integer or real constant, z3.Int(name) or z3.Real(name).
 - a BoolVar as a Boolean constant, z3.Bool(name), which is a formula by itself.
Before solving, the engine translates formulas over OneOfVars and SomeOfVars into its own
encoding, and keeps as written only what it cannot translate. Any z3 operation may combine the
variables: comparisons, arithmetic, string functions such as PrefixOf, And, Or, Not, Implies
and so on, e.g., z3.Implies(physics == "complex", timestep < 0.1) for a OneOfVar physics and a
NumericVar timestep. Four helpers build formulas:
 - Has(s, value), which holds when the value is in the subset that SomeOfVar s takes. It is
   z3's set membership IsMember(value, s).
 - HasAny(s, values), which holds when the subset holds one of the values or more. It is short
   for the Or of the Has tests.
 - HasAtMostOne(s, values), which holds when the subset holds at most one of the values. It is
   short for the And of Not(And(Has(s, a), Has(s, b))) over the pairs of values.
 - In(x, values), which holds when variable x takes one of the values. It is short for the
   Or of the equalities.

The one case is the text of a SomeOfVar. A SomeOfVar may declare a separator, e.g., "%". Its
subset can then also be written as text, its elements joined by the separator, and a formula
may compare a string constant with the variable's name with such a text: z3.String("s") ==
"b%a" holds when the subset is {a, b}, whatever the order. This lets formulas written over
text be used as they are. Spec.normalize(formula) gives a formula this meaning by writing each
such comparison as Has tests on the set, and whatever evaluates a formula of the spec, such as
a guard, evaluates its normalized form.

The spec defines the theory (Phi), i.e., the named formulas that every configuration must
satisfy. Spec.assertions() returns them. The theory consists of:
 - the constraints, normalized.
 - a domain clause for each OneOfVar: it takes one of its values.
 - a domain clause for each SomeOfVar: its set holds only its values.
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
 - skip-if-implied: when each of the stage's remaining variables has exactly one valid value,
   the variables get those values and the stage completes without stopping.
 - auto-defaults: when the stage becomes active, its variables get their defaults, as if the
   user applied them. A stage with auto-defaults also has require-confirm, so that it does not
   close before the user has seen the defaults.

Each declaration checks itself when it is created:
 - OneOfVar and SomeOfVar list at least one value, in a list or tuple, and each value once.
   The values are strings, integers, or numbers with at least one float; the variable is then
   a string, an integer or a real. Strings mixed with numbers, e.g., "4" and 4, are rejected.
   If a SomeOfVar has a separator, the text of each value, str(value), is not empty and does
   not contain it.
 - a default is a value of its variable.
 - a Choice has at least two Whens, a When contains at least one node, and a policy uses only
   the three words above, with auto-defaults only together with require-confirm.
 - every row of a table has one value per column.
A Spec then checks how the declarations fit together:
 - variable, stage, constraint and table names are unique.
 - every variable that a stage, guard, constraint or table uses is declared.
 - a formula is quantifier-free, i.e., a constraint, a table guard or the guard of a When,
   so that it can be decided once its variables have values.
 - in a formula, each variable is a constant of the sort of its kind, and the formula uses
   only z3's own functions.
 - a SomeOfVar's set appears only in Has, and its text, if it has a separator, only in an
   equality with a literal. No formula or table uses an ExternalVar.
 - stages do not share variables.
 - a guard uses only variables of stages that come, in the flattened order, before every
   stage of the node it guards. The guards of the Whens in a Choice use only variables of
   stages before the Choice.
 - every value in a table is a value of the variable of its column, and every literal that
   a OneOfVar or SomeOfVar is compared with, or that Has tests, consists of its values. A
   comparison is an equality or a Distinct of any number of terms, also through a conversion
   between integer and real, e.g., tiles == 5.0.
Checks that need a solver, e.g., if the guards of a Choice cover all cases, are done by the
session.
"""

from __future__ import annotations

import csv
import itertools
import math
import re
from dataclasses import FrozenInstanceError, dataclass, field
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

import z3
from z3 import z3core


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
            object.__setattr__(self, "default", self._declared(self.default))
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

    def _declared(self, value):
        """Return a valid value as the variable declares it, e.g., 1.0 for 1."""
        return value

    def _bind(self):
        """Make the variable its z3 constant, for the kinds that have one."""


class _Constant:
    """The z3 side of a variable: the variable is the z3 constant with its name and sort.

    So a variable can be used in formulas directly, e.g., physics == "complex" builds a z3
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

    # The release is bound here, since z3's module may be gone when Python exits
    def __del__(self, _release=z3.AstRef.__del__):
        # A variable whose checks failed has no constant to release
        if getattr(self, "ast", None) is not None:
            _release(self)

    # A variable cannot be changed, so a copy is the variable itself. Without these, z3's own
    # copy methods would return a bare z3 constant, or fail.
    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


def _as_frozenset(value):
    """Return a list, tuple or set as a frozenset, and any other value unchanged."""
    return frozenset(value) if isinstance(value, (list, tuple, set)) else value


def _check_values(variable, values):
    """Return the values as a tuple and their type ("str", "int" or "real"), or raise for values
    that are not a list or tuple, an empty or repeated list, or values of mixed types."""
    if not isinstance(values, (list, tuple)):
        raise TypeError(f"The values of {variable._describe()} must be a list or tuple, not "
                        f"{values!r}.")
    values = tuple(values)
    if not values:
        raise SpecError(f"{variable._describe()} has no values.")
    value_type = _values_type(values)
    if value_type is None:
        raise TypeError(f"The values of {variable._describe()} must all be strings or all be "
                        f"numbers: {values!r}.")
    repeated = sorted({value for value in values if values.count(value) > 1})
    if repeated:
        raise SpecError(f"{variable._describe()} lists these values more than once: {repeated}.")
    return values, value_type


def _values_type(values):
    """Return "str" if the values are strings, "int" if they are integers, "real" if they are
    numbers with at least one float, or None otherwise."""
    if all(isinstance(v, str) for v in values):
        return "str"
    if all(isinstance(v, int) and not isinstance(v, bool) for v in values):
        return "int"
    if all(_number_problem("real", v) is None for v in values):
        return "real"
    return None


# The z3 sort and the z3 literal of a value, by the type of the values ("str", "int", "real")
_SORTS = MappingProxyType({"str": z3.StringSort, "int": z3.IntSort, "real": z3.RealSort})
_LITERALS = MappingProxyType({"str": z3.StringVal, "int": z3.IntVal, "real": z3.RealVal})


def _type_of(sort):
    """Return "str", "int" or "real" for a string, integer or real sort, or None."""
    return next((value_type for value_type, make in _SORTS.items() if make() == sort), None)


def _type_problem(value_type, value):
    """Return why value is not of the type ("str", "int" or "real"), or None if it is."""
    if value_type == "str":
        return None if isinstance(value, str) else f"{value!r} is not a string"
    return _number_problem(value_type, value)


def _member_problem(variable, value):
    """Return why value is not one of the values of a OneOfVar or SomeOfVar, or None."""
    problem = _type_problem(variable.type, value)
    if problem is None and _value_of(variable, _exact(value)) is None:
        problem = f"{value!r} is not one of its values"
    return problem


@dataclass(eq=False)
class OneOfVar(_Constant, Var):
    """A variable that takes exactly one value from a fixed list of strings, integers or real
    numbers.

    It is a z3 constant of the type of its values: a string, an integer or a real. So it is
    compared and combined as z3 does for that type, e.g., tiles <= cores for integers.
    """

    values: tuple

    def __new__(cls, *args, **kwargs):
        # z3's classes give the operators their meaning, so the class follows the values' type.
        # When no values are given, the class stays as it is. Values that are not a list or
        # tuple are rejected by _check_values.
        chosen = cls
        values = kwargs.get("values", args[1] if len(args) > 1 else None)
        if isinstance(values, (list, tuple)):
            chosen = _NumberOneOfVar if _values_type(values) in ("int", "real") else _StrOneOfVar
        variable = super().__new__(chosen)
        # Python calls __init__ only if the class is cls or a subclass. It is not when
        # dataclasses.replace changes the values of a string OneOfVar to numbers, or back.
        if not isinstance(variable, cls):
            variable.__init__(*args, **kwargs)
        return variable

    def __repr__(self):
        return (f"OneOfVar(name={self.name!r}, default={self.default!r}, label={self.label!r}, "
                f"values={self.values!r})")

    @property
    def type(self):
        """Return "str", "int" or "real", the type of the values."""
        return self._type

    def _describe(self):
        return f"OneOfVar {self.name!r}"

    def _sort(self):
        return _SORTS[self.type]()

    def _check_kind(self):
        values, value_type = _check_values(self, self.values)
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "_type", value_type)

    def _value_problem(self, value):
        return _member_problem(self, value)

    def _declared(self, value):
        return _value_of(self, _exact(value))


class _StrOneOfVar(OneOfVar, z3.SeqRef):
    """A OneOfVar whose values are strings."""


class _NumberOneOfVar(OneOfVar, z3.ArithRef):
    """A OneOfVar whose values are integers or real numbers."""


@dataclass(eq=False)
class SomeOfVar(_Constant, Var, z3.ArrayRef):
    """A variable that takes any subset of a fixed list of strings, integers or real numbers.

    It is a z3 set constant of the type of its values, and its value is a frozenset. With a
    separator, its value can also be written as text: the text of its elements, str(value),
    joined by the separator, e.g., "16, 1" for {1, 16} with separator ", ".
    """

    values: tuple
    separator: str | None = field(default=None, kw_only=True)

    @property
    def type(self):
        """Return "str", "int" or "real", the type of the values."""
        return self._type

    def _sort(self):
        return z3.SetSort(_SORTS[self.type]())

    def _check_kind(self):
        values, value_type = _check_values(self, self.values)
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "_type", value_type)
        if self.separator is not None:
            if not isinstance(self.separator, str) or not self.separator:
                raise TypeError(f"The separator of {self._describe()} must be a non-empty string.")
            bad = sorted(str(v) for v in self.values if not str(v) or self.separator in str(v))
            if bad:
                raise SpecError(f"{self._describe()} has values whose text is empty or contains "
                                f"its separator {self.separator!r}: {bad}.")
        object.__setattr__(self, "default", _as_frozenset(self.default))

    def _value_problem(self, value):
        if not isinstance(value, frozenset):
            return f"{value!r} is not a frozenset"
        problems = sorted(filter(None, (_member_problem(self, e) for e in value)))
        return problems[0] if problems else None

    def _declared(self, value):
        return frozenset(_value_of(self, _exact(e)) for e in value)

    def parse(self, text):
        """Return the values that a text names, and the parts of the text that name no value.

        The text is the elements joined by the separator. Each part is the text of a value,
        str(value), exactly: for an integer value 4, "4" names it, and " 4" or "4.0" do not.
        Empty parts are ignored, so the empty text names the empty set.

        Parameters
        ----------
        text : str
            The text, for a SomeOfVar with a separator.
        """
        if self.separator is None:
            raise ValueError(f"{self._describe()} has no separator, so its value has no text.")
        by_text = {str(v): v for v in self.values}
        values, unknown = set(), []
        for part in text.split(self.separator):
            if part in by_text:
                values.add(by_text[part])
            elif part:
                unknown.append(part)
        return frozenset(values), unknown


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

    It is not a z3 constant and never appears in a formula. A word-only ExternalVar takes only
    a single word of letters, digits, underscores and slashes, e.g., a name used in file names.
    """

    word_only: bool = field(default=False, kw_only=True)

    def _check_kind(self):
        if not isinstance(self.word_only, bool):
            raise TypeError(f"The word_only field of {self._describe()} must be True or False.")

    def _value_problem(self, value):
        if self.word_only and not (isinstance(value, str)
                                   and re.fullmatch(r"[A-Za-z0-9_/]+", value)):
            return f"{value!r} is not a single word of letters, digits, underscores and slashes"
        return None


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

    The formula is z3's set membership IsMember(value, variable).

    Parameters
    ----------
    variable : z3 set expression
        The SomeOfVar, which is its own z3 constant.
    value : str, int or float
        One of the values of the SomeOfVar.
    """
    _set_values(variable, (value,), "Has")
    return z3.IsMember(_LITERALS[_type_of(variable.sort().domain())](value), variable)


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
    value_type = _type_of(variable.sort())
    if value_type is None:
        raise TypeError(f"In needs a string, integer or real expression, not {variable}.")
    for value in values:
        problem = _type_problem(value_type, value)
        if problem:
            raise TypeError(f"In({variable}, ...) has an invalid value: {problem}.")
    if not values:
        return z3.BoolVal(False)
    return z3.Or([variable == value for value in values])


def HasAny(variable, values):
    """Return the formula that holds when the subset that a SomeOfVar takes holds one of the
    values or more, e.g., HasAny(s, ["a", "b"]) holds for {b, c}.

    The formula is the Or of the Has tests, and false for an empty list.

    Parameters
    ----------
    variable : z3 set expression
        The SomeOfVar, which is its own z3 constant.
    values : sequence of str, int or float
        Values of the SomeOfVar.
    """
    values = _set_values(variable, values, "HasAny")
    if not values:
        return z3.BoolVal(False)
    return z3.Or([Has(variable, value) for value in values])


def HasAtMostOne(variable, values):
    """Return the formula that holds when the subset that a SomeOfVar takes holds at most one
    of the values, e.g., HasAtMostOne(s, ["a", "b"]) is false for {a, b, c}.

    The formula is the And of Not(And(Has(s, a), Has(s, b))) over the pairs of values, and true
    for fewer than two values. The pairs make it quadratic in the number of values, which a
    solver handles better than a count of the values (z3's AtMost) for the short lists of a
    spec.

    Parameters
    ----------
    variable : z3 set expression
        The SomeOfVar, which is its own z3 constant.
    values : sequence of str, int or float
        Values of the SomeOfVar.
    """
    values = _set_values(variable, values, "HasAtMostOne")
    if len(values) < 2:
        return z3.BoolVal(True)
    return z3.And([z3.Not(z3.And(Has(variable, a), Has(variable, b)))
                   for a, b in itertools.combinations(values, 2)])


def _set_values(variable, values, where):
    """Return the values of a helper on a SomeOfVar as a tuple, after checking the variable
    and each value as Has does, so that a wrong value is found even when the helper's formula
    does not use it."""
    _check_expression(variable, where)
    if isinstance(values, str):
        raise TypeError(f"{where}({variable}, ...) needs a list of values, not a string.")
    values = tuple(values)
    sort = variable.sort()
    is_set = isinstance(sort, z3.ArraySortRef) and sort.range() == z3.BoolSort()
    value_type = _type_of(sort.domain()) if is_set else None
    if value_type is None:
        raise TypeError(f"{where} needs a set of strings, integers or reals, such as a "
                        f"SomeOfVar, not {variable}.")
    for value in values:
        problem = _type_problem(value_type, value)
        if problem:
            raise TypeError(f"{where}({variable}, ...) has an invalid value: {problem}.")
    return values


def _has_parts(expr):
    """Return (constant, literal) if expr is a formula that Has builds, i.e., a set constant
    tested for a literal (see _literal), or None if it is not."""
    if not z3.is_select(expr) or expr.num_args() != 2:
        return None
    constant, literal = expr.arg(0), _literal(expr.arg(1))
    return (constant, literal) if _is_variable_constant(constant) and literal is not None \
        else None


def _check_formula(value, where):
    """Raise TypeError if value is not a z3 Boolean expression in z3's main context.

    The variables are constants of the main context. The spec also compares the subterms of
    its formulas by their ids, and z3 numbers ids separately in each context.
    """
    if not z3.is_bool(value):
        raise TypeError(f"{where} must be a z3 Boolean expression, not {value!r}.")
    if value.ctx is not z3.main_ctx():
        raise TypeError(f"{where} must be built in z3's main context, where the variables are.")


def _walk(formula, skip=None):
    """Return the subterms of a formula, each once, in the order of a depth-first walk.

    A subterm whose id is in skip is left out, with its own subterms, unless the walk reaches
    them in another way.

    The walk uses z3's low-level API (z3core), which is several times faster than z3's Python
    objects. Each subterm is a tuple of:
     - its pointer, which stays valid while the formula exists.
     - its id.
     - the kind of term, the kind of its function and its children, as _node returns them.
     - the ids of its children.
    """
    ref = formula.ctx_ref()
    root = formula.as_ast()
    subterms, seen, todo = [], set(), [(root, z3core.Z3_get_ast_id(ref, root))]
    while todo:
        ast, key = todo.pop()
        if key in seen or (skip is not None and key in skip):
            continue
        seen.add(key)
        kind, operation, children = _node(ref, ast)
        keys = [z3core.Z3_get_ast_id(ref, child) for child in children]
        subterms.append((ast, key, kind, operation, children, keys))
        todo.extend(zip(children, keys))
    return subterms


def _node(ref, ast):
    """Return the kind of a term (z3.Z3_APP_AST, z3.Z3_QUANTIFIER_AST, ...), the kind of its
    function (z3.Z3_OP_...) or None for a quantifier or a bound variable, and its children,
    i.e., its arguments or the body of a quantifier.

    The term and its children are pointers of z3's low-level API (z3core).
    """
    kind = z3core.Z3_get_ast_kind(ref, ast)
    if kind == z3.Z3_APP_AST or kind == z3.Z3_NUMERAL_AST:
        app = z3core.Z3_to_app(ref, ast)
        children = [z3core.Z3_get_app_arg(ref, app, i)
                    for i in range(z3core.Z3_get_app_num_args(ref, app))]
        return kind, z3core.Z3_get_decl_kind(ref, z3core.Z3_get_app_decl(ref, app)), children
    if kind == z3.Z3_QUANTIFIER_AST:
        return kind, None, [z3core.Z3_get_quantifier_body(ref, ast)]
    return kind, None, []


def _expr(ast, ctx):
    """Return the z3 Python object of a pointer of z3's low-level API.

    The object has the class of its sort, e.g., SeqRef for a string, which _literal needs. z3
    has no public function for this. Its private _to_expr_ref is in z3 4.12.3 and 4.16.0, the
    oldest and newest versions that pyproject.toml allows.
    """
    return z3.z3._to_expr_ref(ast, ctx)


def _and(formulas):
    """Return z3.And(formulas) for a non-empty list of Boolean formulas in one context.

    The formula is built with z3's low-level API. z3.And builds the same formula, but checks
    and converts each part first, which is slow for many formulas.
    """
    return _connect(z3core.Z3_mk_and, formulas)


def _or(formulas):
    """Return z3.Or(formulas) for a non-empty list of Boolean formulas in one context, as _and
    does."""
    return _connect(z3core.Z3_mk_or, formulas)


def _connect(make, formulas):
    """Return the formula that a low-level function of z3 (Z3_mk_and or Z3_mk_or) makes of
    the formulas."""
    ctx = formulas[0].ctx
    args = (z3.Ast * len(formulas))(*[formula.as_ast() for formula in formulas])
    return z3.BoolRef(make(ctx.ref(), len(formulas), args), ctx)


def _formula_parts(formula, subterms=None):
    """Return the variables of a formula, the functions it declares, and where each variable is.

    Shared subterms are visited once. The result consists of:
     - the uninterpreted constants, i.e., the variables.
     - the applications of functions that the formula declares itself.
     - the parents of each constant, i.e., the terms that have the constant as an argument, as
       a mapping from the constant's id to a list of terms.
    The subterms, if given, are those of _walk(formula, skip) for some skip, and the result
    lists only what they contain.
    """
    constants, functions, parents, ctx = [], [], {}, formula.ctx
    subterms = _walk(formula) if subterms is None else subterms
    for ast, _, _, operation, children, _ in subterms:
        if operation == z3.Z3_OP_UNINTERPRETED:
            (constants if not children else functions).append(_expr(ast, ctx))
    if constants:
        variables = {constant.get_id() for constant in constants}
        for ast, _, _, _, _, keys in subterms:
            if variables.intersection(keys):
                parent = _expr(ast, ctx)
                for key in keys:
                    if key in variables:
                        parents.setdefault(key, []).append(parent)
    return constants, functions, parents


def formula_variables(formula):
    """Return the names of the variables that a formula mentions, as a frozenset.

    Parameters
    ----------
    formula : z3 Boolean expression
        A formula whose constants are named after the variables.
    """
    constants, _, _ = _formula_parts(formula)
    return frozenset(const.decl().name() for const in constants)


def _subset_is(variable, elements, tests):
    """Return the formula that the subset of a SomeOfVar is exactly the elements.

    The elements, all values of the variable, are in the subset and the other values are not.
    The tests are Has(variable, value) and its negation for each value.
    """
    return _and([inside if value in elements else outside
                 for value, (inside, outside) in zip(variable.values, tests)])


def _subset_formula(variable, elements, subsets):
    """Return _subset_is for a variable and elements, taking it from, or adding it to, a
    dictionary by (variable name, elements).

    The dictionary also keeps the tests of _subset_is by variable name, so that they are built
    once.
    """
    key = (variable.name, elements)
    if key not in subsets:
        if variable.name not in subsets:
            subsets[variable.name] = [(test, z3.Not(test))
                                      for test in (Has(variable, v) for v in variable.values)]
        subsets[key] = _subset_is(variable, elements, subsets[variable.name])
    return subsets[key]


def _comparisons(formula, subterms):
    """Return the equalities and Distincts of a formula that compare a variable, by the id of
    each of their terms.

    Each one is a tuple of the comparison, its terms and their ids. A conversion between
    integer and real around a term, e.g., ToReal(tiles) in tiles == 5.0, is left out. The
    subterms are those of _walk(formula).
    """
    ref, ctx = formula.ctx_ref(), formula.ctx
    conversions = (z3.Z3_OP_TO_REAL, z3.Z3_OP_TO_INT)
    result = {}
    for ast, _, _, operation, children, _ in subterms:
        if operation != z3.Z3_OP_EQ and operation != z3.Z3_OP_DISTINCT:
            continue
        terms, variable = [], False
        for term in children:
            _, function, args = _node(ref, term)
            while function in conversions and len(args) == 1:
                term = args[0]
                _, function, args = _node(ref, term)
            variable = variable or (function == z3.Z3_OP_UNINTERPRETED and not args)
            terms.append(term)
        if variable:
            keys = [z3core.Z3_get_ast_id(ref, term) for term in terms]
            comparison = (_expr(ast, ctx), [_expr(term, ctx) for term in terms], keys)
            for key in dict.fromkeys(keys):
                result.setdefault(key, []).append(comparison)
    return result


def _sort_name(sort):
    """Return the name of a z3 sort for messages, e.g., String, Int or Set(String)."""
    if isinstance(sort, z3.ArraySortRef):
        return f"Set({sort.domain().name()})"
    return sort.name()


def _compared_literal(atom, constant):
    """Return what the literal stands for (see _literal) if atom is constant == literal or
    constant != literal, in either order, else None."""
    if atom.decl().kind() not in (z3.Z3_OP_EQ, z3.Z3_OP_DISTINCT) or atom.num_args() != 2:
        return None
    left, right = atom.arg(0), atom.arg(1)
    return _literal(right if left.eq(constant) else left)


def _literal(expr):
    """Return what a z3 literal stands for: a str for a string, a Fraction for a number, or None
    if expr is not a literal."""
    if z3.is_string_value(expr):
        return expr.as_string()
    if z3.is_int_value(expr):
        return Fraction(expr.as_long())
    if z3.is_rational_value(expr):
        return expr.as_fraction()
    return None


def _exact(value):
    """Return what a value stands for as a z3 literal (see _literal): a str as it is, a number
    as a Fraction. z3 reads a float from its shortest decimal text, so 0.1 is exactly 1/10."""
    return value if isinstance(value, str) else Fraction(str(value))


def _value_of(variable, literal):
    """Return the value of a OneOfVar or SomeOfVar, as declared, that a literal stands for (see
    _literal and _exact), or None if it stands for none of its values."""
    for value in variable.values:
        if _exact(value) == literal:
            return value
    return None


# Constraints and tables


@dataclass(frozen=True)
class Constraint:
    """A named formula with an error message and a source.

    The provenance says where the formula comes from.
    """

    name: str
    formula: z3.BoolRef
    message: str
    provenance: str = ""

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise TypeError(f"A constraint name must be a non-empty string, not {self.name!r}.")
        _check_formula(self.formula, f"The formula of constraint {self.name!r}")
        if not isinstance(self.message, str):
            raise TypeError(f"The message of constraint {self.name!r} must be a string.")
        if not isinstance(self.provenance, str):
            raise TypeError(f"The provenance of constraint {self.name!r} must be a string.")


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
POLICY_WORDS = frozenset({"require-confirm", "skip-if-implied", "auto-defaults"})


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
        if "auto-defaults" in policy and "require-confirm" not in policy:
            raise SpecError(
                f"Stage {self.name!r} has auto-defaults without require-confirm; a stage whose "
                f"defaults are applied when it becomes active must wait for a confirmation."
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


def _pipeline_walk(pipeline, guards=()):
    """Yield (stage, guards above it) for each stage, in the flattened order."""
    for node in pipeline:
        if isinstance(node, Stage):
            yield node, guards
        elif isinstance(node, When):
            yield from _pipeline_walk(node.pipeline, guards + (node.guard,))
        else:
            for when in node.whens:
                yield from _pipeline_walk(when.pipeline, guards + (when.guard,))


def stages(pipeline):
    """Return the stages of a pipeline in the flattened order.

    The flattened order lists the stages as they appear in the pipeline, descending into
    Whens in the order written.

    Parameters
    ----------
    pipeline : sequence of Stage, When and Choice
        The pipeline.
    """
    return tuple(stage for stage, _ in _pipeline_walk(pipeline))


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
    for stage, guards in _pipeline_walk(pipeline):
        if stage.name == stage_name:
            if not guards:
                return z3.BoolVal(True)
            return guards[0] if len(guards) == 1 else z3.And(*guards)
    raise KeyError(f"The pipeline has no stage named {stage_name!r}.")


def variables_before(pipeline, stage_name):
    """Return the variables of the stages before a stage, in the flattened order.

    These are for the session: to revert to a stage, and to decide what a query about a
    variable of the stage assumes.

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
        return _subset_formula(variable, value, {})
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
        # Many constraints and tables test a SomeOfVar for the same subset, so the formula of
        # each (variable, subset) is built once
        subsets = {}
        # The subterms with arguments of the formulas without a SomeOfVar's text so far
        plain = set()
        result = [Assertion("constraint", c.name, self._normalize(c.formula, subsets, plain))
                  for c in self.constraints]
        for variable in self.variables:
            if isinstance(variable, OneOfVar):
                formula = In(variable, variable.values)
                result.append(Assertion("domain", variable.name, formula))
            elif isinstance(variable, SomeOfVar):
                values = z3.EmptySet(_SORTS[variable.type]())
                for value in variable.values:
                    values = z3.SetAdd(values, _LITERALS[variable.type](value))
                result.append(Assertion("domain", variable.name, z3.IsSubset(variable, values)))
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
        # Tables repeat their cells, so the formula of each cell is built once
        cells = {}

        def cell(variable, value):
            if isinstance(variable, SomeOfVar):
                return _subset_formula(variable, value, subsets)
            key = (variable.name, type(value), value)
            if key not in cells:
                cells[key] = _cell(variable, value)
            return cells[key]

        for table in self.tables:
            columns = [self._by_name[name] for name in table.columns]
            rows = [_and([cell(variable, value) for variable, value in zip(columns, row)])
                    for row in table.rows]
            formula = _or(rows) if rows else z3.BoolVal(False)
            if table.guard is not None:
                formula = z3.Implies(self._normalize(table.guard, subsets, plain), formula)
            result.append(Assertion("table", table.name, formula))
        return tuple(result)

    def normalize(self, formula):
        """Return the formula with each comparison of a SomeOfVar's text with a literal written
        as Has tests on its set.

        For a SomeOfVar s with separator "%", z3.String("s") == "b%a" becomes the And of
        Has(s, "a"), Has(s, "b") and Not(Has(s, v)) for the other values v, and != becomes its
        negation. A literal that names something other than a value gives False. Everything
        else is unchanged.

        Parameters
        ----------
        formula : z3 Boolean expression
            A formula over the spec's variables, e.g., a constraint or a guard.
        """
        return self._normalize(formula, {})

    def _normalize(self, formula, subsets, plain=None):
        """Return the normalized formula, taking the subset formulas from, and adding them
        to, a dictionary by (variable name, subset).

        A subterm with arguments whose id is in plain, i.e., one of a formula without a
        SomeOfVar's text, is not looked into again. When this formula has no such text either,
        its subterms with arguments are added to plain.
        """
        subterms = _walk(formula, plain)
        texts = []
        for ast, _, _, operation, children, _ in subterms:
            if operation == z3.Z3_OP_UNINTERPRETED and not children:
                constant = _expr(ast, formula.ctx)
                variable = self._by_name.get(constant.decl().name())
                if isinstance(variable, SomeOfVar) and variable.separator is not None \
                        and constant.sort() == z3.StringSort():
                    texts.append((constant, variable))
        if not texts:
            if plain is not None:
                plain.update(key for _, key, _, _, children, _ in subterms if children)
            return formula
        parents = _formula_parts(formula, subterms)[2]
        replacements = []
        for constant, variable in texts:
            for atom in parents.get(constant.get_id(), []):
                literal = _compared_literal(atom, constant)
                if isinstance(literal, str):
                    values, unknown = variable.parse(literal)
                    equal = z3.BoolVal(False) if unknown \
                        else _subset_formula(variable, values, subsets)
                    is_equality = atom.decl().kind() == z3.Z3_OP_EQ
                    replacements.append((atom, equal if is_equality else z3.Not(equal)))
        return z3.substitute(formula, *replacements) if replacements else formula

    def write(self, directory, header=""):
        """Write the spec as files, for reading and debugging.

        The files are:
         - SPEC.txt: the header, then the number of variables, constraints and tables.
         - variables.csv: one line per variable, with its kind and its values.
         - constraints.txt: each constraint's name, provenance, message and formula.
         - one CSV file per table, whose first lines give the table's name, guard and
           provenance. A SomeOfVar cell is its sorted values joined by "|".
        Formulas are written in SMT-LIB form, since z3's usual printing shortens large
        formulas. The table files of an earlier write to the directory are removed first.

        Parameters
        ----------
        directory : str or Path
            The directory to write into. It is created if needed.
        header : str
            A text for the top of SPEC.txt, e.g., the sources of the spec.
        """
        def one_line(formula):
            return " ".join(formula.sexpr().split())

        def text(value):
            if isinstance(value, frozenset):
                return "|".join(sorted(str(v) for v in value))
            return str(value)

        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        for old in directory.glob("table_*.csv"):
            old.unlink()
        counts = (f"{len(self.variables)} variables, {len(self.constraints)} constraints, "
                  f"{len(self.tables)} tables")
        (directory / "SPEC.txt").write_text((header + "\n\n" if header else "") + counts + "\n")
        with open(directory / "variables.csv", "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["name", "kind", "values"])
            for variable in self.variables:
                kind = next(k for k in (OneOfVar, SomeOfVar, NumericVar, BoolVar, ExternalVar)
                            if isinstance(variable, k))
                values = getattr(variable, "values", ())
                writer.writerow([variable.name, kind.__name__, "|".join(str(v) for v in values)])
        with open(directory / "constraints.txt", "w") as f:
            for c in self.constraints:
                f.write(f"name: {c.name}\nprovenance: {c.provenance}\nmessage: {c.message}\n"
                        f"{c.formula.sexpr()}\n\n")
        for i, table in enumerate(self.tables):
            name = re.sub(r"[^A-Za-z0-9_.-]+", "_", table.name)
            with open(directory / f"table_{i:03d}_{name}.csv", "w", newline="") as f:
                f.write(f"# table: {table.name}\n")
                guard = one_line(table.guard) if table.guard is not None else ""
                f.write(f"# guard: {guard}\n# provenance: {table.provenance}\n")
                writer = csv.writer(f)
                writer.writerow(table.columns)
                writer.writerows([text(v) for v in row] for row in table.rows)

    def validate(self):
        """Check how the declarations fit together. Raise SpecError for the first problem.

        This method is called when the spec is created. The checks that need a solver are done
        by the session.
        """
        self._check_unique_names()
        order = stages(self.pipeline)
        stage_of = self._check_stages(order)
        self._check_guards(self.pipeline, 0, order, stage_of)
        # The subterms with arguments of the formulas checked so far. Constraints and table
        # guards share many of them, and each is checked once.
        checked = set()
        for constraint in self.constraints:
            self._check_terms(constraint.formula, f"Constraint {constraint.name!r}", checked)
        for table in self.tables:
            self._check_table(table, checked)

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

    def _check_terms(self, formula, where, checked=None):
        """Raise SpecError unless the formula's constants and functions fit the declarations.

        The checks are:
         - the formula is quantifier-free.
         - each constant is a declared variable, not an ExternalVar.
         - each constant has the sort of its variable's kind. A SomeOfVar with a separator may
           also appear as a string constant, i.e., its text.
         - a SomeOfVar's set appears only in Has, and its text only in an equality with a literal.
         - a literal that a OneOfVar is compared with, that Has tests, or that a SomeOfVar's text
           is compared with, consists of the variable's values.
         - the formula declares no functions of its own.
        The checks are local to a subterm and its arguments, so a subterm with arguments whose
        id is in checked, i.e., one of a formula that passed, is not checked again. The
        subterms with arguments of this formula are added to checked when it passes. A
        constant has no arguments, so its uses outside such subterms are always checked.
        """
        subterms = _walk(formula, checked)
        for ast, _, kind, _, _, _ in subterms:
            if kind == z3.Z3_QUANTIFIER_AST:
                raise SpecError(f"{where} contains the quantified formula "
                                f"{_expr(ast, formula.ctx)}; formulas are quantifier-free, so that "
                                f"they can be decided once their variables have values.")
        constants, functions, parents = _formula_parts(formula, subterms)
        comparisons = _comparisons(formula, subterms)
        for const in sorted(constants, key=lambda c: (c.decl().name(), c.sort().name())):
            name = const.decl().name()
            self._check_declared((name,), where)
            variable = self._by_name[name]
            uses = parents.get(const.get_id(), [])
            if isinstance(variable, ExternalVar):
                atom = f" in {min(uses, key=str)}" if uses else ""
                raise SpecError(
                    f"{where} uses {variable._describe()}{atom}; an ExternalVar cannot appear "
                    f"in a formula."
                )
            text = isinstance(variable, SomeOfVar) and const.sort() == z3.StringSort()
            if const.sort() != variable.sort() and not (text and variable.separator):
                hint = (" or, as its text, a String constant, if it declares a separator"
                        if isinstance(variable, SomeOfVar) else "")
                raise SpecError(
                    f"{where} uses {variable._describe()} as a {_sort_name(const.sort())} "
                    f"constant; expected a {_sort_name(variable.sort())} constant{hint}."
                )
            # Of the terms that use the variable wrongly, the message names the first in
            # printed order. Printing a z3 term is slow, so only those terms are printed.
            problems = [(parent, problem) for parent in uses
                        if (problem := _use_problem(variable, const, text, parent)) is not None]
            if problems:
                parent, (used, why) = min(problems, key=lambda p: str(p[0]))
                raise SpecError(f"{where} uses {used} in {parent}; {why}")
            if isinstance(variable, OneOfVar):
                self._check_compared_literals(variable, const, comparisons, where)
        for function in functions:
            raise SpecError(
                f"{where} applies the function {function.decl().name()!r}, which the formula "
                f"declares itself; formulas use only z3's own functions."
            )
        if checked is not None:
            checked.update(key for _, key, _, _, children, _ in subterms if children)

    def _check_compared_literals(self, variable, const, comparisons, where):
        """Raise SpecError if a OneOfVar is compared with a literal that is not one of its
        values, in an equality or a Distinct of any number of terms.

        The comparisons are those of _comparisons, by the id of each of their terms.
        """
        key = const.get_id()
        for atom, terms, keys in comparisons.get(key, ()):
            literals = [_literal(term) for term, other in zip(terms, keys) if other != key]
            unknown = [lit for lit in literals
                       if lit is not None and _value_of(variable, lit) is None]
            if unknown:
                shown = ", ".join(repr(u) if isinstance(u, str) else str(u) for u in unknown)
                verb = "is not one of its values" if len(unknown) == 1 else \
                    "are not among its values"
                raise SpecError(f"{where} uses {variable._describe()} in {atom}; {shown} "
                                f"{verb}.")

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
        """Raise SpecError unless the guard fits the declarations and uses only variables of
        stages before position first.
        """
        where = f"The guard {guard} of {node}"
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

    def _check_table(self, table, checked=None):
        """Raise SpecError for undeclared or ExternalVar columns, a guard that does not fit the
        declarations, or values outside their variable's values.

        The guard is checked as _check_terms does, with the subterms in checked.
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
            self._check_terms(table.guard, f"The guard of table {table.name!r}", checked)
        columns = [self._by_name[name] for name in table.columns]
        for i, row in enumerate(table.rows):
            for variable, value in zip(columns, row):
                problem = variable._value_problem(value)
                if problem:
                    raise SpecError(
                        f"{where}, row {i}, column {variable.name!r}: {problem} "
                        f"({variable._describe()})."
                    )


def _use_problem(variable, const, text, parent):
    """Return why a term may not use the constant of a OneOfVar or SomeOfVar, or None.

    The result is the two parts of the message around the term: what is used, and why it may
    not be used there. A OneOfVar's comparisons are checked by Spec._check_compared_literals,
    so for a OneOfVar the result is None.
    """
    if text:
        literal = _compared_literal(parent, const)
        if not isinstance(literal, str):
            return (f"the text of {variable._describe()}",
                    f"the text can appear only in an equality with a literal, such as "
                    f"{variable.name} == \"a{variable.separator}b\".")
        unknown = variable.parse(literal)[1]
    elif isinstance(variable, SomeOfVar):
        has = _has_parts(parent)
        if has is None:
            return (variable._describe(),
                    f"a SomeOfVar can appear only in Has({variable.name}, value).")
        unknown = [] if _value_of(variable, has[1]) is not None else [has[1]]
    else:
        return None
    if not unknown:
        return None
    shown = ", ".join(repr(u) if isinstance(u, str) else str(u) for u in unknown)
    verb = "is not one of its values" if len(unknown) == 1 else "are not among its values"
    return variable._describe(), f"{shown} {verb}."
