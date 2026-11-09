"""Queries on the theory (Phi) and a partial assignment (sigma).

The engine answers the following queries:
 - valid: can variable x take value o, given the rest of the assignment?
 - rows: which values of several variables are valid, given the rest of the assignment?
 - implied: which variables have exactly one valid value?
 - consistent: is the assignment satisfiable with the theory?
 - explain: why is value o invalid for variable x? The answer names the assertions of the
   theory and the assigned variables that exclude it.

The engine runs in its own z3 context and solves the encoding of the theory (see _encoding),
not the theory as the spec writes it.

Value o is valid for variable x when the theory, the rest of the assignment and x = o can
all hold together. The engine decides this with one solver check per value. The assignment is
not added to a solver: each check passes it along (as assumptions), so no solver keeps an
assignment from one check to the next.

The engine uses two solvers with the same theory:
 - one for valid, rows, implied and consistent.
 - one for explain. In it, each assertion is switched on by its own Boolean, its tracker, and
   every check switches all trackers on. When a value is invalid, the solver names the
   trackers it needed, i.e., the assertions that exclude the value. This solver is built when
   the first explanation is asked for, because the trackers make every check slower.
When the encoding keeps atoms as written, the solvers work on z3 strings for those atoms, and
their memory can grow without bound over many checks. The engine does not limit it; a spec whose
encoding keeps nothing does not have this problem.

For a SomeOfVar, valid and explain take either a whole subset or one of its values. One value v
asks whether v can be in the subset while the variable's other values stay in or out as the
assignment has them, as an entry of rows does. For example, with "energy" chosen and a
constraint that excludes "energy" and "mass" together, "mass" is invalid: adding it to the
choice would break the constraint. An ExternalVar is always valid.

A check can end without an answer (unknown), e.g., on nonlinear arithmetic or strings, or
when it reaches the time limit. The engine never treats such an answer as valid
or invalid:
 - valid, consistent and the entries of rows are None instead of True or False.
 - a variable is implied only if every other value is invalid.
 - explain returns None.
A query with such answers logs one warning that lists them, with the reason z3 gives.

The assignment may include ExternalVars, e.g., a path. The solver does not see them, so they
are left out of every check.
"""

import logging
import warnings
from dataclasses import dataclass

import z3

from ._encoding import MAX_TUPLES, encode
from .spec import BoolVar, ExternalVar, OneOfVar, SomeOfVar

#: The default time limit of each check, in milliseconds.
TIMEOUT_MS = 1_000


@dataclass(frozen=True)
class Explanation:
    """Why a value is invalid: the assertions and the assigned variables that exclude it.

    The assertions are (kind, name) pairs, as in Spec.assertions().
    """

    assertions: frozenset
    variables: frozenset


class Engine:
    """Answers queries on the theory of a spec, in its own z3 context."""

    def __init__(self, spec, max_tuples=MAX_TUPLES, timeout_ms=TIMEOUT_MS):
        """Encode the spec's theory, in a new z3 context, and add it to a solver.

        Parameters
        ----------
        spec : Spec
            The spec.
        max_tuples : int
            Passed to the encoding: the largest number of cases into which it splits an atom.
            An atom with more cases is kept as written.
        timeout_ms : int or None
            The time limit of each check. A check that reaches it is undecided. None sets no
            limit.
        """
        self.spec = spec
        self.encoding = encode(spec, z3.Context(), max_tuples)
        self.ctx = self.encoding.ctx
        self.timeout_ms = timeout_ms
        self.formulas = [a.formula for a in self.encoding.assertions]
        # Each assertion switched on by its tracker, and the assertion of each tracker, by its
        # id. An assertion that is true, e.g., the domain clause of a SomeOfVar, excludes nothing.
        self.trackers, self.tracked, self.named = [], [], {}
        for assertion in (a for a in self.encoding.assertions if not z3.is_true(a.formula)):
            # Named with the encoding's prefix, which no variable's name starts with
            tracker = z3.Bool(f"{self.encoding.prefix}track {len(self.trackers)}", self.ctx)
            self.trackers.append(tracker)
            self.tracked.append(z3.Implies(tracker, assertion.formula))
            self.named[tracker.get_id()] = (assertion.kind, assertion.name)
        self.solver = self._solver(self.formulas)
        self.explainer = None
        if self.encoding.kept:
            names = sorted({f"{k.kind} {k.name!r}" for k in self.encoding.kept})
            warnings.warn(f"The encoding keeps {len(self.encoding.kept)} atoms as written, in "
                          f"{', '.join(names)}; queries on them may be undecided, and the "
                          f"solvers' memory may grow with every check.", stacklevel=2)

    # Queries

    def valid(self, sigma, name, value):
        """Return True if the variable can take the value given the rest of the assignment.

        Return False if it cannot, and None if the solver does not decide.

        Parameters
        ----------
        sigma : mapping of str to value
            The (partial) assignment, with values as in the spec. The value of the variable
            itself, if any, is ignored; for one value of a SomeOfVar, only that value's part.
        name : str
            The name of the variable.
        value : str, frozenset, int, float or bool
            A value as in the spec. For a SomeOfVar, a whole subset, or one of its values: can
            the value be in the subset, with the other values as the assignment has them?
        """
        if isinstance(self.spec.variable(name), ExternalVar):
            return True
        undecided = {}
        literals = [literal for literal, _ in self._assumptions(sigma, name, value)]
        answer = self._check(literals + list(self.encoding.literals(name, value)), undecided,
                             f"{name}={value!r}")
        _warn("valid", undecided)
        return answer

    def rows(self, sigma, names):
        """Return, for each variable, which of its options are valid.

        The options are the values of a OneOfVar, True and False for a BoolVar, and the values
        of a SomeOfVar, where a value is valid if it can be in the subset while the other values
        stay in or out as the assignment has them. An option is valid (True), invalid (False)
        or undecided (None), given the assignment without the variable's own value (for a
        value of a SomeOfVar, without only that value's part).

        Parameters
        ----------
        sigma : mapping of str to value
            The (partial) assignment, with values as in the spec.
        names : sequence of str
            Variables of kind OneOfVar, SomeOfVar or BoolVar.
        """
        undecided = {}
        result = {name: self._row(sigma, name, undecided) for name in names}
        _warn("rows", undecided)
        return result

    def implied(self, sigma, names):
        """Return the implied value of each variable that has exactly one valid value.

        A variable is implied only if every other value is invalid. For a SomeOfVar, the
        implied value is the subset, when each of its values is either forced into it or
        excluded from it, with the other values as the assignment has them. As for rows, the
        variables are of kind OneOfVar, SomeOfVar or BoolVar.

        Parameters
        ----------
        sigma : mapping of str to value
            The (partial) assignment, with values as in the spec.
        names : sequence of str
            Variables of kind OneOfVar, SomeOfVar or BoolVar.
        """
        implied, undecided = {}, {}
        for name in names:
            row = self._row(sigma, name, undecided)
            if isinstance(self.spec.variable(name), SomeOfVar):
                can_be_out = {v: self._check([a for a, _ in self._assumptions(sigma, name, v)]
                                             + [z3.Not(literal)], undecided,
                                             f"{name} without {v!r}")
                              for v, literal in self._options(name)}
                if all(row[v] is not None and can_be_out[v] is not None
                       and row[v] != can_be_out[v] for v in row):
                    implied[name] = frozenset(v for v in row if row[v])
            elif None not in row.values() and list(row.values()).count(True) == 1:
                implied[name] = next(option for option, valid in row.items() if valid)
        _warn("implied", undecided)
        return implied

    def consistent(self, sigma):
        """Return True if the assignment is satisfiable with the theory, False if it is not,
        and None if the solver does not decide.

        Parameters
        ----------
        sigma : mapping of str to value
            The (partial) assignment, with values as in the spec.
        """
        undecided = {}
        literals = [literal for literal, _ in self._assumptions(sigma)]
        answer = self._check(literals, undecided, "the assignment")
        _warn("consistent", undecided)
        return answer

    def explain(self, sigma, name, value):
        """Return why the variable cannot take the value, or None if it can or if the solver
        does not decide.

        The answer is a set of assertions and assigned variables that together exclude the
        value (an unsat core). It is not necessarily the smallest such set.

        Parameters
        ----------
        sigma : mapping of str to value
            The (partial) assignment, with values as in the spec. The value of the variable
            itself, if any, is ignored; for one value of a SomeOfVar, only that value's part.
        name : str
            The name of the variable.
        value : str, frozenset, int, float or bool
            A value as in the spec. For a SomeOfVar, a whole subset, or one of its values: why
            can the value not be in the subset, with the other values as the assignment has
            them? The explanation may then name the variable itself.
        """
        if isinstance(self.spec.variable(name), ExternalVar):
            return None
        assumed = self._assumptions(sigma, name, value)
        owner = {literal.get_id(): variable for literal, variable in assumed}
        literals = [literal for literal, _ in assumed] + list(self.encoding.literals(name, value))
        undecided, solver = {}, self._explaining()
        answer = self._check(self.trackers + literals, undecided, f"{name}={value!r}", solver)
        _warn("explain", undecided)
        if answer is not False:
            return None
        core = solver.unsat_core()
        return Explanation(
            assertions=frozenset(self.named[c.get_id()] for c in core if c.get_id() in self.named),
            variables=frozenset(owner[c.get_id()] for c in core if c.get_id() in owner),
        )

    # Helpers

    def _solver(self, formulas):
        """Return a new solver with the definitions of the encoding, the formulas and the time
        limit."""
        solver = z3.Solver(ctx=self.ctx)
        if self.timeout_ms is not None:
            solver.set("timeout", self.timeout_ms)
        solver.add(list(self.encoding.definitions) + formulas)
        return solver

    def _explaining(self):
        """Return the solver for explain, with every assertion behind its tracker."""
        if self.explainer is None:
            self.explainer = self._solver(self.tracked)
        return self.explainer

    def _assumptions(self, sigma, name=None, value=None):
        """Return the literals of the assignment that a query about the value of a variable
        assumes, each with the name of its variable.

        The literals of ExternalVars and of the variable itself are left out. For one value of
        a SomeOfVar, only the literal of that value is left out: the variable's other values
        stay in or out as the assignment has them.
        """
        variable = self.spec.variable(name) if name is not None else None
        one_value = isinstance(variable, SomeOfVar) and not isinstance(
            value, (frozenset, set, list, tuple))
        pairs = []
        for other, other_value in sigma.items():
            if isinstance(self.spec.variable(other), ExternalVar):
                continue
            literals = self.encoding.literals(other, other_value)
            if other == name:
                if not one_value:
                    continue
                # One literal per value of the SomeOfVar, in the order of its values
                literals = [lit for v, lit in zip(variable.values, literals) if v != value]
            pairs += [(literal, other) for literal in literals]
        return pairs

    def _row(self, sigma, name, undecided):
        """Return whether each option of a variable is valid, given the rest of the
        assignment."""
        row = {}
        for option, literal in self._options(name):
            assumed = [lit for lit, _ in self._assumptions(sigma, name, option)]
            row[option] = self._check(assumed + [literal], undecided, f"{name}={option!r}")
        return row

    def _check(self, literals, undecided, label, solver=None):
        """Return True (sat), False (unsat) or None (unknown) for the theory and the literals.

        For unknown, add the label of the check and z3's reason to undecided.
        """
        solver = solver if solver is not None else self.solver
        result = solver.check(*literals)
        if result == z3.unknown:
            undecided[label] = solver.reason_unknown()
            return None
        return result == z3.sat

    def _options(self, name):
        """Return (option, literal) for each option of a variable, as rows reports them."""
        variable = self.spec.variable(name)
        if isinstance(variable, (OneOfVar, SomeOfVar)):
            return [(v, self.encoding.indicators[(name, v)]) for v in variable.values]
        if isinstance(variable, BoolVar):
            constant = self.encoding.constants[name]
            return [(True, constant), (False, z3.Not(constant))]
        raise ValueError(f"{variable._describe()} has no list of options.")


def _warn(query, undecided):
    """Log the checks of a query that the solver did not decide, if any, in one warning."""
    if undecided:
        checks = "; ".join(f"{label} ({reason})" for label, reason in undecided.items())
        logging.getLogger(__name__).warning("%s: the solver did not decide %d check(s): %s",
                                            query, len(undecided), checks)
