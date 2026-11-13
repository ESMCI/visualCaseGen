"""Queries on the theory (Phi) and a partial assignment (sigma).

The engine answers the following queries:
 - valid: can variable x take value o, given the rest of the assignment?
 - validities: which values of several variables are valid, given the rest of the assignment?
 - implied: which variables have exactly one valid value?
 - consistent: is the assignment satisfiable with the theory?
 - satisfiable: are the assignment and some formulas of the spec, such as guards, satisfiable
   with the theory?
 - determined: in two configurations that agree on some variables, does a variable have the
   same value?
 - explain: why is value o invalid for variable x? The answer names the assertions of the
   theory and the assigned variables that exclude it.

The engine runs in its own z3 context and solves the encoding of the theory (see _encoding),
not the theory as the spec writes it.

Value o is valid for variable x when the theory, the rest of the assignment and x = o can
all hold together. The engine decides this with one solver check per value. The assignment is
not added to a solver: each check passes it along (as assumptions), so no solver keeps an
assignment from one check to the next.

The engine uses three solvers with the same theory:
 - one for the queries valid, validities, implied, consistent and satisfiable.
 - one for explain. In it, each assertion is switched on by its own Boolean, its tracker, and
   every check switches all trackers on. When a value is invalid, the solver names the
   trackers it needed, i.e., the assertions that exclude the value. This solver is built when
   the first explanation is asked for, because the trackers make every check slower.
 - one for determined. It holds the theory twice, the second time with every variable renamed,
   so that one check can compare two configurations. It is built on the first such question,
   and discard_determined frees it when no more are expected, e.g., after the startup checks.
A formula of the spec that is not in the theory, such as a guard, is rewritten like the theory
before it is checked (see Encoding.rewrite). If it keeps atoms as written, their linking
clauses are added to the solvers, which then keep them.
When the encoding keeps atoms as written, the solvers work on z3 strings for those atoms, and
their memory can grow without bound over many checks. The engine does not limit it; a spec whose
encoding keeps nothing does not have this problem.

For a SomeOfVar, valid and explain take either a whole subset or one of its values. One value v
asks whether v can be in the subset while the variable's other values stay in or out as the
assignment has them, as an entry of validities does. For example, with "energy" chosen and a
constraint that excludes "energy" and "mass" together, "mass" is invalid: adding it to the
choice would break the constraint. An ExternalVar is always valid.

A variable is implied when it has exactly one valid value. The engine finds it with two checks:
it asks the solver for any configuration without the variable's value and reads the value
there, then checks that no other value is possible. For a SomeOfVar that has a value in the
assignment, each of its values is judged in the same way, with the other values as the
assignment has them. A real number is reported only if a float holds it exactly, e.g., 0.5 but
not 1/3.

A check can end without an answer (unknown), e.g., on nonlinear arithmetic or strings, or
when it reaches the time limit. The engine never treats such an answer as valid
or invalid:
 - valid, consistent and the entries of validities are None instead of True or False.
 - a variable is implied only if every other value is invalid.
 - explain returns None.
A query with such answers logs one warning that lists them, with the reason z3 gives.

The assignment may include ExternalVars, e.g., a path. The solver does not see them, so they
are left out of every check.
"""

import logging
import warnings
from dataclasses import dataclass
from fractions import Fraction

import z3

from ._encoding import MAX_TUPLES, encode
from .spec import BoolVar, ExternalVar, NumericVar, OneOfVar, SomeOfVar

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
        # Linking clauses added for formulas outside the theory, and the variables linked so far
        self.links, self.linked = [], set(self.encoding.links)
        self.solver = self._solver(self.formulas)
        self.explainer = None
        self.paired = None
        # The formula that a variable takes the same value in both copies (see _same), by name
        self.same = {}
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
        _warn_undecided("valid", undecided)
        return answer

    def validities(self, sigma, names):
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
        result = {name: self._validity(sigma, name, undecided) for name in names}
        _warn_undecided("validities", undecided)
        return result

    def implied(self, sigma, names):
        """Return the implied value of each variable that has exactly one valid value.

        A variable is implied only if every other value is invalid. For a SomeOfVar, the
        implied value is a subset. If the SomeOfVar has a value in the assignment, the subset
        is implied when each of its values is either forced into it or excluded from it, with
        the other values as the assignment has them.

        Parameters
        ----------
        sigma : mapping of str to value
            The (partial) assignment, with values as in the spec.
        names : sequence of str
            Variables of any kind except ExternalVar.
        """
        implied, undecided = {}, {}
        for name in names:
            variable = self.spec.variable(name)
            if isinstance(variable, ExternalVar):
                raise ValueError(f"{variable._describe()} has no value that the solver can "
                                 f"imply.")
            if isinstance(variable, SomeOfVar) and name in sigma:
                forced = [self._only_value(sigma, name, v, undecided) for v in variable.values]
                if None not in forced:
                    implied[name] = frozenset(v for v, inside in zip(variable.values, forced)
                                              if inside)
            else:
                value = self._only_value(sigma, name, None, undecided)
                if value is not None:
                    implied[name] = value
        _warn_undecided("implied", undecided)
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
        _warn_undecided("consistent", undecided)
        return answer

    def satisfiable(self, sigma, formulas, timeout_ms=None):
        """Return True if the assignment and the formulas are satisfiable with the theory,
        False if they are not, and None if the solver does not decide.

        Parameters
        ----------
        sigma : mapping of str to value
            The (partial) assignment, with values as in the spec.
        formulas : sequence of z3 Boolean expressions
            Formulas over the spec's variables, e.g., guards. They are normalized (see
            Spec.normalize) and rewritten like the theory.
        timeout_ms : int or None
            The time limit of this check. None uses the engine's.
        """
        undecided = {}
        literals = [literal for literal, _ in self._assumptions(sigma)]
        answer = self._check(literals + [self._formula(f) for f in formulas], undecided,
                             "the formulas", timeout_ms=timeout_ms)
        _warn_undecided("satisfiable", undecided)
        return answer

    def determined(self, formulas, agreements, name, timeout_ms=None):
        """Return whether a variable takes the same value in any two configurations that agree
        on some variables.

        The question is asked of two copies of the theory, i.e., two configurations that each
        satisfy it. The formulas hold in the first one. Each agreement is a condition and some
        variables: if the condition holds in the first configuration, the variables take the
        same values in both. The variable is determined if it then takes the same value in both.
        For example, with a table that gives y for each value of x, y is determined by the
        agreement (True, ["x"]).

        Return (True, None) if the variable is determined, (False, (value, other)) with two of
        its values if it is not, and (None, None) if the solver does not decide.

        Parameters
        ----------
        formulas : sequence of z3 Boolean expressions
            Formulas over the spec's variables that hold in the first configuration.
        agreements : sequence of (z3 Boolean expression, sequence of str)
            The conditions, on the first configuration, and the variables that agree when they
            hold. ExternalVars are left out.
        name : str
            The name of the variable.
        timeout_ms : int or None
            The time limit of this check. None uses the engine's.
        """
        solver = self._pairing()
        assumed = [self._formula(f) for f in formulas]
        for condition, names in agreements:
            same = [self._same(other) for other in names
                    if not isinstance(self.spec.variable(other), ExternalVar)]
            if same:
                assumed.append(z3.Implies(self._formula(condition), z3.And(same)))
        assumed.append(z3.Not(self._same(name)))
        undecided = {}
        answer = self._check(assumed, undecided, f"{name} determined", solver, timeout_ms)
        _warn_undecided("determined", undecided)
        if answer is None:
            return None, None
        if answer is False:
            return True, None
        model = solver.model()
        return False, (self._value(model, name), self._value(model, name, copy=True))

    def discard_determined(self):
        """Discard the solver for determined, to free its memory. A later question builds it
        again."""
        self.paired = None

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
        _warn_undecided("explain", undecided)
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
        solver.add(list(self.encoding.definitions) + self.links + formulas)
        return solver

    def _explaining(self):
        """Return the solver for explain, with every assertion behind its tracker."""
        if self.explainer is None:
            self.explainer = self._solver(self.tracked)
        return self.explainer

    def _pairing(self):
        """Return the solver for determined, with the theory and its renamed copy."""
        if self.paired is None:
            self.paired = self._solver(self.formulas)
            self.paired.add(self._copy(list(self.encoding.definitions) + self.links
                                       + self.formulas))
        return self.paired

    def _copy(self, formulas):
        """Return the formulas with each constant replaced by its copy (see _copy_of).

        The constants are those of the NumericVars and BoolVars, the indicators, and the
        constants of the variables that linking clauses tie to their indicators. All formulas
        are renamed in one call of z3's substitute.
        """
        constants = (list(self.encoding.constants.values())
                     + list(self.encoding.indicators.values())
                     + [self.spec.variable(name).translate(self.ctx)
                        for name in sorted(self.linked)])
        pairs = [(c, self._copy_of(c)) for c in constants]
        if len(formulas) < 2:
            return [z3.substitute(f, *pairs) for f in formulas]
        return z3.substitute(z3.And(formulas), *pairs).children()

    def _copy_of(self, constant):
        """Return the copy of a constant.

        The copy is named with the encoding's prefix twice, e.g., !!physics for physics and
        !!!physics="simple" for !physics="simple". No variable or indicator name starts with
        it, so a copy never takes the name of another constant.
        """
        return z3.Const(f"{self.encoding.prefix * 2}{constant.decl().name()}", constant.sort())

    def _terms(self, name):
        """Return the constants and indicators that hold the value of a variable."""
        variable = self.spec.variable(name)
        if isinstance(variable, (OneOfVar, SomeOfVar)):
            return [self.encoding.indicators[(name, v)] for v in variable.values]
        return [self.encoding.constants[name]]

    def _same(self, name):
        """Return the formula that a variable takes the same value in both copies."""
        if name not in self.same:
            self.same[name] = z3.And([term == self._copy_of(term) for term in self._terms(name)])
        return self.same[name]

    def _value(self, model, name, copy=False):
        """Return the value of a variable in a model, as in the spec, or None for a number that
        is not rational.

        With copy, the value of its copy. A real number is a Fraction unless it is an integer.
        """
        variable = self.spec.variable(name)
        terms = self._terms(name)
        if copy:
            terms = [self._copy_of(term) for term in terms]
        values = [model.eval(term, model_completion=True) for term in terms]
        if isinstance(variable, OneOfVar):
            return next((v for v, value in zip(variable.values, values) if z3.is_true(value)),
                        None)
        if isinstance(variable, SomeOfVar):
            return frozenset(v for v, value in zip(variable.values, values) if z3.is_true(value))
        if isinstance(variable, BoolVar):
            return z3.is_true(values[0])
        if z3.is_int_value(values[0]):
            return values[0].as_long()
        if not z3.is_rational_value(values[0]):
            return None
        number = values[0].as_fraction()
        return int(number) if number.denominator == 1 else number

    def _only_value(self, sigma, name, element, undecided):
        """Return the only value that a variable can take given the rest of the assignment, or
        None if it can take several or the solver does not decide.

        With element, a value of a SomeOfVar, return True if the element must be in the subset
        and False if it must be out, with the other values as the assignment has them.
        """
        assumed = [literal for literal, _ in self._assumptions(sigma, name, element)]
        label = name if element is None else f"{name} with {element!r}"
        if self._check(assumed, undecided, label) is not True:
            return None
        model = self.solver.model()
        if element is None:
            value = self._value(model, name)
            if isinstance(value, Fraction):
                # A float stands for its shortest decimal text, as in the spec
                exact = float(value)
                value = exact if Fraction(str(exact)) == value else None
            if value is None:
                return None
            other = z3.Not(z3.And(list(self.encoding.literals(name, value))))
        else:
            indicator = self.encoding.indicators[(name, element)]
            value = z3.is_true(model.eval(indicator, model_completion=True))
            other = z3.Not(indicator) if value else indicator
        if self._check(assumed + [other], undecided, f"{label} other than {value!r}") is False:
            return value
        return None

    def _formula(self, formula):
        """Return a formula of the spec normalized and rewritten in the engine's context.

        The linking clauses that it needs and the solvers do not have yet are added to them.
        """
        rewritten, links, kept = self.encoding.rewrite(self.spec.normalize(formula))
        if kept:
            warnings.warn(f"The formula {formula} keeps {len(kept)} atoms as written; queries "
                          f"on it may be undecided.", stacklevel=3)
        for name, clause in links.items():
            if name not in self.linked:
                self.linked.add(name)
                self.links.append(clause)
                for solver in (self.solver, self.explainer):
                    if solver is not None:
                        solver.add(clause)
                if self.paired is not None:
                    self.paired.add(clause, *self._copy([clause]))
        return rewritten

    def _assumptions(self, sigma, name=None, value=None):
        """Return the literals of the assignment that a query about the value of a variable
        assumes, each with the name of its variable.

        The literals of ExternalVars and of the variable itself are left out. For one value of
        a SomeOfVar, only the literal of that value is left out: the variable's other values
        stay in or out as the assignment has them.
        """
        return self._assumptions_of(sigma, name)(value)

    def _assumptions_of(self, sigma, name):
        """Return a function that gives _assumptions(sigma, name, value) for a value.

        The literals of the other variables are built once, so that a query about many values
        of one variable does not build them again for each value.
        """
        variable = self.spec.variable(name) if name is not None else None
        before, own, after = [], [], []
        part = before
        for other, other_value in sigma.items():
            if isinstance(self.spec.variable(other), ExternalVar):
                continue
            literals = self.encoding.literals(other, other_value)
            if other == name:
                # One literal per value of a SomeOfVar, in the order of its values
                if isinstance(variable, SomeOfVar):
                    own = list(zip(variable.values, literals))
                part = after
                continue
            part.extend((literal, other) for literal in literals)

        def assumed(value):
            if isinstance(value, (frozenset, set, list, tuple)):
                return before + after
            return before + [(lit, name) for v, lit in own if v != value] + after

        return assumed

    def _validity(self, sigma, name, undecided):
        """Return whether each option of a variable is valid, given the rest of the
        assignment."""
        result = {}
        assumptions = self._assumptions_of(sigma, name)
        for option, literal in self._options(name):
            assumed = [lit for lit, _ in assumptions(option)]
            result[option] = self._check(assumed + [literal], undecided, f"{name}={option!r}")
        return result

    def _check(self, literals, undecided, label, solver=None, timeout_ms=None):
        """Return True (sat), False (unsat) or None (unknown) for the theory and the literals.

        For unknown, add the label of the check and z3's reason to undecided. A time limit
        given here holds for this check only.
        """
        solver = solver if solver is not None else self.solver
        if timeout_ms is None:
            result = solver.check(*literals)
        else:
            solver.set("timeout", timeout_ms)
            try:
                result = solver.check(*literals)
            finally:
                # z3 reads the largest unsigned 32-bit number as no limit
                solver.set("timeout", self.timeout_ms if self.timeout_ms is not None
                           else 4294967295)
        if result == z3.unknown:
            undecided[label] = solver.reason_unknown()
            return None
        return result == z3.sat

    def _options(self, name):
        """Return (option, literal) for each option of a variable, as validities reports them."""
        variable = self.spec.variable(name)
        if isinstance(variable, (OneOfVar, SomeOfVar)):
            return [(v, self.encoding.indicators[(name, v)]) for v in variable.values]
        if isinstance(variable, BoolVar):
            constant = self.encoding.constants[name]
            return [(True, constant), (False, z3.Not(constant))]
        raise ValueError(f"{variable._describe()} has no list of options.")


def _warn_undecided(query, undecided):
    """Log the checks of a query that the solver did not decide, if any, in one warning."""
    if undecided:
        checks = "; ".join(f"{label} ({reason})" for label, reason in undecided.items())
        logging.getLogger(__name__).warning("%s: the solver did not decide %d check(s): %s",
                                            query, len(undecided), checks)
