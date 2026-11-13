"""The encoding of the theory (Phi) that the engine solves at runtime.

The spec writes the theory in z3 over string, integer, real and Boolean constants. Solving
formulas over strings is slow, so the engine first translates the theory in its own z3
context, into an equivalent encoding in which a OneOfVar and a SomeOfVar are each a set of
Booleans.

The encoding consists of:
 - a constant for each NumericVar (an integer or a real) and each BoolVar (a Boolean).
 - an indicator, i.e., a Boolean that is true when a variable takes a value:
    - for each value of a OneOfVar, with the condition that at most one of them is true. The
      domain clause of the OneOfVar says that at least one is true.
    - for each value of a SomeOfVar, true when the value is in the subset.
   The indicators are the whole encoding of a OneOfVar or SomeOfVar.
 - the assertions of the spec, which are automatically rewritten as described below.

The rewrite keeps the Boolean connectives (And, Or, Not, Implies, Xor, If and == over
Booleans) and rewrites each atom, i.e., each part whose top is not a connective, by the first
rule that applies:
 1. x == v or x != v, for a OneOfVar x and one of its values v, e.g., physics == "complex"
    or tiles == 4: the indicator of (x, v), or its negation.
 2. Has(s, v), for a SomeOfVar s and one of its values v: the indicator of (s, v).
 3. any other atom without a SomeOfVar, e.g., x == y, PrefixOf("ab", x), StrToInt(x) > n or
    n > 3: the atom is split into cases, one for each combination of values of its OneOfVars.
    In each case, the values are put into the atom and the result is simplified. What remains
    is true, false, or a smaller formula over the atom's NumericVars and BoolVars. The atom then
    says: one of the cases holds, together with what remains in it. For example, with
    x taking "1" or "12", StrToInt(x) > n becomes Or(And(x is "1", 1 > n), And(x is "12",
    12 > n)). An atom without OneOfVars, such as n > 3, is only simplified.
 4. any other atom: kept as written.
Rule 1 is a shortcut for the most common atom. Rule 3 would give the same formula for x == v,
and an equivalent one for x != v (the Or of the other indicators of x), but only after putting
each value of x into the atom in turn.

Rule 3 gives up, and the atom is kept as written, when:
 - the atom has more than max_tuples cases.
 - what remains in a case has no variables but is not true or false, e.g., 2/0 == 5 from
   Length(x) / 0 == 5: z3 leaves division by zero open, so only a solver can say more.
 - what remains in a case still contains strings.
An atom that tests a SomeOfVar with Has inside another term, such as If(Has(s, "a"), n, 0) > 3,
is kept as written too. An atom kept as written still contains the z3 constants of its
OneOfVars and SomeOfVars. Linking clauses tie each of these constants to the variable's
indicators. For a OneOfVar, the constant takes one of the variable's values, and the indicator
of value v is true exactly when the constant is v. For example, for x taking "a" or "b": x is
"a" or "b", and !x="a" is true exactly when x is "a". For a SomeOfVar, whose constant is a set,
the indicator of v is true exactly when v is in the set. The set may hold other elements too:
the spec lets formulas test only the variable's values, so no formula can tell.

The domain clause of a SomeOfVar says that its set holds only its values. In the encoding it
becomes true: any choice of the indicators of a SomeOfVar is a subset of its values.

The indicators are named so that they never take the name of a variable of the spec: !x="v"
for (x, v) of a OneOfVar and !s has "v" for (s, v) of a SomeOfVar, with the value written in
JSON (!physics="complex", !tiles=4) and as many "!"s as needed so that no variable name starts
with them. The other constants keep the variables' names.
"""

import itertools
import json
import math
from dataclasses import dataclass
from types import MappingProxyType

import z3
from z3 import z3core

from .spec import Assertion, BoolVar, NumericVar, OneOfVar, SomeOfVar
from .spec import (_LITERALS, _expr, _formula_parts, _has_parts, _is_variable_constant, _literal,
                   _node, _number_problem, _value_of)

#: The default of max_tuples: the largest number of cases into which rule 3 splits an atom.
MAX_TUPLES = 100_000


@dataclass(frozen=True)
class KeptAtom:
    """An atom kept as written (in z3's default context), the assertion it is in, and why."""

    atom: z3.BoolRef
    kind: str
    name: str
    reason: str


@dataclass(frozen=True, eq=False)
class Encoding:
    """The encoding of a spec's theory in a z3 context. Built by encode.

    It consists of:
     - spec: the spec it encodes.
     - ctx: the z3 context of all its formulas.
     - constants: the constant of each NumericVar and BoolVar, by name.
     - indicators: the indicator of each (name, value) of a OneOfVar or SomeOfVar.
     - definitions: the formulas that the encoding adds to the assertions, i.e., that at most
       one indicator of each OneOfVar is true, and the linking clauses.
     - assertions: the rewritten assertions, with the kinds and names of Spec.assertions().
     - kept: the atoms kept as written.
     - prefix: the start of the indicators' names, e.g., "!". No variable's name starts with
       it, so a constant named with it never clashes with a variable.
     - links: the linking clauses among the definitions, by the name of their variable.
     - max_tuples: the largest number of cases into which rule 3 splits an atom.
    """

    spec: object
    ctx: z3.Context
    constants: MappingProxyType
    indicators: MappingProxyType
    definitions: tuple
    assertions: tuple
    kept: tuple
    prefix: str
    links: MappingProxyType
    max_tuples: int

    def rewrite(self, formula):
        """Return a formula of the spec rewritten by the rules above, with what it needs.

        This is how a formula that is not part of the theory, such as a guard, is solved
        together with the encoding. The result consists of:
         - the rewritten formula, in the encoding's context.
         - the linking clauses of the variables of its atoms kept as written, by name. Some of
           them may be in the encoding already (see links).
         - the atoms kept as written, with kind "formula" and the formula as name.

        Parameters
        ----------
        formula : z3 Boolean expression
            A normalized formula over the spec's variables (see Spec.normalize).
        """
        encoder = _Encoder(self.spec, self.ctx, self.max_tuples)
        encoder.constants, encoder.indicators = self.constants, self.indicators
        encoder.prefix = self.prefix
        rewritten = encoder._rewrite(formula)
        kept = tuple(KeptAtom(atom, "formula", str(formula), encoder.reasons[atom.get_id()])
                     for atom in _atoms(formula) if atom.get_id() in encoder.reasons)
        return rewritten, MappingProxyType(encoder.links), kept

    def literals(self, name, value):
        """Return the formulas, in the encoding's context, that say a variable takes a value.

        A OneOfVar gives its indicator, and a SomeOfVar, for a subset, the indicator or its
        negation for each of its values, or, for one of its values, the indicator of that value,
        i.e., the value is in the subset. A NumericVar gives an equality, and a BoolVar its
        constant or its negation. A
        number outside the bounds of its NumericVar is accepted. The bounds are part of the
        theory, so a solver check that assumes such a number is unsatisfiable.

        Parameters
        ----------
        name : str
            The name of the variable.
        value : str, frozenset, int, float or bool
            A value as in the spec. For a SomeOfVar, a subset (a frozenset, set, list or
            tuple) or one of its values.
        """
        variable = self.spec.variable(name)
        if isinstance(variable, SomeOfVar) and isinstance(value, (set, list, tuple)):
            value = frozenset(value)
        if isinstance(variable, SomeOfVar) and not isinstance(value, frozenset):
            problem = variable._value_problem(frozenset({value}))
            if problem:
                raise ValueError(f"{value!r} for {variable._describe()}: {problem}.")
            return (self.indicators[(name, value)],)
        if isinstance(variable, NumericVar):
            problem = _number_problem(variable.type, value)
        elif isinstance(variable, (OneOfVar, SomeOfVar, BoolVar)):
            problem = variable._value_problem(value)
        else:
            problem = "it is not in the encoding"
        if problem:
            raise ValueError(f"{value!r} for {variable._describe()}: {problem}.")
        if isinstance(variable, OneOfVar):
            return (self.indicators[(name, value)],)
        if isinstance(variable, SomeOfVar):
            return tuple(self.indicators[(name, v)] if v in value
                         else z3.Not(self.indicators[(name, v)]) for v in variable.values)
        constant = self.constants[name]
        if isinstance(variable, BoolVar):
            return (constant if value else z3.Not(constant),)
        # z3 converts the number as it does in the spec's formulas
        return (constant == value,)


def encode(spec, ctx, max_tuples=MAX_TUPLES):
    """Return the encoding of a spec's theory in a z3 context.

    Parameters
    ----------
    spec : Spec
        The spec.
    ctx : z3.Context
        The context of the encoding, normally the engine's own.
    max_tuples : int
        The largest number of cases into which rule 3 splits an atom. An atom with more cases
        is kept as written.
    """
    return _Encoder(spec, ctx, max_tuples).run()


# Helpers on z3 expressions

_CONNECTIVES = frozenset({z3.Z3_OP_AND, z3.Z3_OP_OR, z3.Z3_OP_NOT, z3.Z3_OP_IMPLIES,
                          z3.Z3_OP_XOR})
_STRING_SORTS = frozenset({z3.Z3_SEQ_SORT, z3.Z3_RE_SORT, z3.Z3_CHAR_SORT})


def _is_connective(expr):
    """Return True if the top of a Boolean expression is a connective."""
    if not z3.is_app(expr):
        return False
    kind = expr.decl().kind()
    if kind in (z3.Z3_OP_ITE, z3.Z3_OP_EQ, z3.Z3_OP_DISTINCT):
        # As in _connective_parts, the last argument decides
        return z3.is_bool(expr.arg(expr.num_args() - 1))
    return kind in _CONNECTIVES


def _connective_parts(ref, ast):
    """Return the kind of function of a term (z3.Z3_OP_...), or None, and, if the term is a
    connective (see _is_connective), the pointers and ids of its parts, else None.

    The term is a pointer of z3's low-level API (z3core), as are the parts.
    """
    _, operation, parts = _node(ref, ast)
    if operation in (z3.Z3_OP_ITE, z3.Z3_OP_EQ, z3.Z3_OP_DISTINCT):
        # The last part is a branch of an ITE or a term that = or Distinct compares. A
        # Distinct may have only one part.
        sort = z3core.Z3_get_sort(ref, parts[-1])
        if z3core.Z3_get_sort_kind(ref, sort) != z3.Z3_BOOL_SORT:
            return operation, None
    elif operation not in _CONNECTIVES:
        return operation, None
    return operation, [(part, z3core.Z3_get_ast_id(ref, part)) for part in parts]


def _atoms(formula):
    """Return the atoms of a formula, each once."""
    atoms, seen, todo = [], set(), [formula]
    while todo:
        expr = todo.pop()
        if expr.get_id() not in seen:
            seen.add(expr.get_id())
            if _is_connective(expr):
                todo.extend(expr.children())
            elif not (z3.is_true(expr) or z3.is_false(expr)):
                atoms.append(expr)
    return atoms


def _subterms(expr):
    """Yield each subterm of expr once."""
    seen, todo = set(), [expr]
    while todo:
        term = todo.pop()
        if term.get_id() not in seen:
            seen.add(term.get_id())
            yield term
            todo.extend(term.children())


def _conjunction(parts, ctx):
    """Return the And of parts, a single part itself, or true for none."""
    if len(parts) < 2:
        return parts[0] if parts else z3.BoolVal(True, ctx)
    return z3.And(parts)


def _disjunction(parts, ctx):
    """Return the Or of parts, a single part itself, or false for none."""
    if len(parts) < 2:
        return parts[0] if parts else z3.BoolVal(False, ctx)
    return z3.Or(parts)


class _KeepAsWritten(Exception):
    """Raised inside the rewrite of an atom that is to be kept as written, with the reason."""


class _Encoder:
    """The state of one call of encode. It is discarded when the encoding is built."""

    def __init__(self, spec, ctx, max_tuples):
        self.spec, self.ctx, self.max_tuples = spec, ctx, max_tuples
        self.variables = {v.name: v for v in spec.variables}
        self.constants, self.indicators, self.definitions, self.links = {}, {}, [], {}
        self.rewritten, self.reasons = {}, {}
        self.decls = {}

    def run(self):
        """Declare the constants and indicators, rewrite every assertion, return the result."""
        self._declare()
        assertions = self.spec.assertions()
        encoded = []
        for a in assertions:
            if a.kind == "domain" and isinstance(self.variables[a.name], SomeOfVar):
                formula = z3.BoolVal(True, self.ctx)
            else:
                formula = self._rewrite(a.formula)
            encoded.append(Assertion(a.kind, a.name, formula))
        # Looking for the kept atoms walks every assertion, so it is skipped when none is kept
        kept = tuple(KeptAtom(atom, a.kind, a.name, self.reasons[atom.get_id()])
                     for a in assertions for atom in _atoms(a.formula)
                     if atom.get_id() in self.reasons) if self.reasons else ()
        return Encoding(self.spec, self.ctx, MappingProxyType(self.constants),
                        MappingProxyType(self.indicators),
                        tuple(self.definitions + list(self.links.values())), tuple(encoded), kept,
                        self.prefix, MappingProxyType(self.links), self.max_tuples)

    def _declare(self):
        """Make the constants, the indicators, and the condition that at most one indicator of
        each OneOfVar is true."""
        prefix = "!"
        while any(name.startswith(prefix) for name in self.variables):
            prefix += "!"
        self.prefix = prefix
        for name, variable in self.variables.items():
            if isinstance(variable, OneOfVar):
                indicators = [z3.Bool(f"{prefix}{name}={json.dumps(v)}", self.ctx)
                              for v in variable.values]
                self.indicators.update(zip(((name, v) for v in variable.values), indicators))
                self.definitions.append(z3.AtMost(*indicators, 1))
            elif isinstance(variable, SomeOfVar):
                for v in variable.values:
                    self.indicators[(name, v)] = z3.Bool(f"{prefix}{name} has {json.dumps(v)}",
                                                         self.ctx)
            elif isinstance(variable, (NumericVar, BoolVar)):
                self.constants[name] = variable.translate(self.ctx)

    def _rewrite(self, expr):
        """Return expr rewritten in the encoding's context.

        A connective is rewritten after its parts. The parts wait on a stack, not in nested
        calls, so a formula of any depth can be rewritten. The walk uses z3's low-level API
        (z3core), which is several times faster than z3's Python objects; only the atoms and
        the rewritten formulas are Python objects.
        """
        ref, source, rewritten = expr.ctx_ref(), expr.ctx, self.rewritten
        root = expr.as_ast()
        todo = [(root, z3core.Z3_get_ast_id(ref, root), None)]
        while todo:
            ast, key, parts = todo.pop()
            if key in rewritten:
                continue
            if parts is not None:
                rewritten[key] = self._connective(ref, source, ast, parts)
                continue
            operation, parts = _connective_parts(ref, ast)
            if operation == z3.Z3_OP_TRUE or operation == z3.Z3_OP_FALSE:
                rewritten[key] = z3.BoolVal(operation == z3.Z3_OP_TRUE, self.ctx)
            elif parts is None:
                rewritten[key] = self._rewrite_atom(_expr(ast, source))
            else:
                todo.append((ast, key, parts))
                todo.extend((part, part_key, None) for part, part_key in parts
                            if part_key not in rewritten)
        return rewritten[expr.get_id()]

    def _connective(self, ref, source, ast, parts):
        """Return the same connective as ast, in the encoding's context, over the rewritten
        parts."""
        decl = z3core.Z3_get_app_decl(ref, z3core.Z3_to_app(ref, ast))
        key = z3core.Z3_get_ast_id(ref, z3core.Z3_func_decl_to_ast(ref, decl))
        if key not in self.decls:
            self.decls[key] = z3.FuncDeclRef(decl, source).translate(self.ctx)
        args = (z3.Ast * len(parts))(*[self.rewritten[part_key].as_ast() for _, part_key in parts])
        return _expr(z3core.Z3_mk_app(self.ctx.ref(), self.decls[key].ast, len(parts), args),
                     self.ctx)

    def _rewrite_atom(self, atom):
        """Return an atom rewritten by the first rule that applies."""
        # Rule 1: a OneOfVar compared with one of its values
        if (z3.is_eq(atom) or z3.is_distinct(atom)) and atom.num_args() == 2:
            for side, other in ((atom.arg(0), atom.arg(1)), (atom.arg(1), atom.arg(0))):
                variable = self.variables.get(side.decl().name()) if _is_variable_constant(side) \
                    else None
                literal = _literal(other) if isinstance(variable, OneOfVar) else None
                value = _value_of(variable, literal) if literal is not None else None
                if value is not None:
                    indicator = self.indicators[(variable.name, value)]
                    return z3.Not(indicator) if z3.is_distinct(atom) else indicator
        # Rule 2: membership in a SomeOfVar
        has = _has_parts(atom)
        if has:
            variable = self.variables[has[0].decl().name()]
            return self.indicators[(variable.name, _value_of(variable, has[1]))]
        constants, _, _ = _formula_parts(atom)
        variables = [(c, self.variables[c.decl().name()])
                     for c in sorted(constants, key=lambda c: c.decl().name())]
        ones = [(c, v) for c, v in variables if isinstance(v, OneOfVar)]
        # Rule 3, or rule 4 when rule 3 gives up
        try:
            if any(isinstance(v, SomeOfVar) for _, v in variables):
                raise _KeepAsWritten("Has inside another term")
            return self._substitute(atom, ones)
        except _KeepAsWritten as keep:
            return self._keep(atom, variables, str(keep))

    def _substitute(self, atom, ones):
        """Split the atom into cases, one for each combination of values of its OneOfVars, and
        return the Or of the cases (rule 3).

        Each case is the And of its indicators and what remains of the atom in it. Raise
        _KeepAsWritten if there are more than max_tuples cases, if what remains in a case has
        no variables but is not true or false, or if it contains strings.
        """
        domains = [variable.values for _, variable in ones]
        if math.prod(len(d) for d in domains) > self.max_tuples:
            raise _KeepAsWritten(f"more than {self.max_tuples} cases")
        cases = []
        for case in itertools.product(*domains):
            values = [(c, _LITERALS[v.type](value)) for (c, v), value in zip(ones, case)]
            remains = z3.simplify(z3.substitute(atom, *values))
            if not (z3.is_true(remains) or z3.is_false(remains)):
                if not any(_is_variable_constant(t) for t in _subterms(remains)):
                    raise _KeepAsWritten("not decided by simplifying")
                if any(t.sort().kind() in _STRING_SORTS for t in _subterms(remains)):
                    raise _KeepAsWritten("strings remain")
            if not z3.is_false(remains):
                parts = [self.indicators[(v.name, value)] for (_, v), value in zip(ones, case)]
                if not z3.is_true(remains):
                    parts.append(remains.translate(self.ctx))
                cases.append(_conjunction(parts, self.ctx))
        return _disjunction(cases, self.ctx)

    def _keep(self, atom, variables, reason):
        """Return an atom kept as written, and add the linking clauses of its variables."""
        self.reasons[atom.get_id()] = reason
        for _, variable in variables:
            if isinstance(variable, (OneOfVar, SomeOfVar)) and variable.name not in self.links:
                self.links[variable.name] = self._linking_clauses(variable)
        return atom.translate(self.ctx)

    def _linking_clauses(self, variable):
        """Return the clauses that relate a variable's z3 constant to its indicators."""
        constant = variable.translate(self.ctx)
        if isinstance(variable, OneOfVar):
            tests = [constant == v for v in variable.values]
            clauses = [_disjunction(tests, self.ctx)]
        else:
            tests = [z3.IsMember(_LITERALS[variable.type](v, self.ctx), constant)
                     for v in variable.values]
            clauses = []
        clauses += [self.indicators[(variable.name, v)] == test
                    for v, test in zip(variable.values, tests)]
        return _conjunction(clauses, self.ctx)
