"""The session: the user's choices (sigma), the configuration and the stage pipeline.

A session owns its spec, engine and the user's choices, and gives views of them
(session.views and session.stage_views, see views). There is no module-level or class-level
state, so several sessions can exist in one process.

The session's state is the user's choices (sigma): the values the user has set, including the
defaults that were applied (see apply_defaults and auto-defaults below), a confirmation for
each stage with the require-confirm policy, and the reopened stage, if any, i.e., a closed
stage the user went back to (see reopen below).
The configuration (sigma-bar) is the user's choices, the values that the skip-if-implied
policy sets, and the implied values of the variables of skipped stages. It is derived after
every transition (see Settling below).

The user's choices change only through six transitions:
 - assign(x, o): set variable x of the active stage to value o, if the engine shows o as
   valid. Otherwise assign refuses it: for an invalid o, with an explanation; for an o the
   engine cannot decide, with a message that says so and no explanation.
 - clear(x): unset variable x of the active stage.
 - revert(stage): unset the variables and confirmations of the stage and of all stages after it.
 - reopen(stage): go back to a closed stage and keep its values. The variables and
   confirmations of the stages after it are unset, and so is its own confirmation. The stage
   is then the active stage, although its variables have values, until the user's choices in
   it change or the user confirms it. Its policies do not close it in the meantime. Assigning
   a variable the value the user chose, or clearing a value that a policy set, changes no
   choice.
 - confirm(stage): mark the active stage as confirmed, once its variables have values. For a
   reopened stage, confirming it also lets the pipeline walk go on.
 - apply_defaults(stage): set each unassigned variable of the active stage that has a default
   to that default, if it is valid. The defaults are checked one at a time, in the order of the
   variables, as assign would check them. The values become the user's choices.
A transition that makes a stage with the auto-defaults policy the active stage, i.e., the stage
was not active before it, or the transition reverts to it or to an earlier stage, which unsets
its variables, also applies the stage's defaults as apply_defaults does, in the same
transition. So does creating the session, if the first active stage has auto-defaults. A
reopened stage keeps its values, so reopening applies no defaults.
To change a variable of an earlier stage, the user reopens that stage first, or reverts to it,
which also unsets the stage's own variables. Since assign accepts only values the engine shows
as valid, the theory and the user's choices always remain satisfiable together.

The pipeline walk uses the configuration and works as follows:
 - A When is entered into only if its guard holds, and skipped otherwise.
 - A Choice is visited like the list of its Whens. The startup check guarantees that exactly
   one of their guards holds, so once one holds, the stages of the others are skipped.
 - A stage is open if one of its variables is unassigned, if it has the require-confirm policy
   and is not confirmed, or if it is the reopened stage. The pipeline walk stops at the first
   open (active) stage.
Guards are evaluated in their normalized form (see spec): the values are substituted and the
result simplified, and a solver check on the guard decides what simplifying leaves open. Values
are available because a guard uses only variables of earlier stages, and each of those has a
value when the pipeline walk reaches the guard: it is assigned in a closed stage, or its stage
was skipped and settling sets its implied value at the guard. The session checks when it is
created that such a value is always implied. An implied value can still be missing, e.g., a
real number that a float cannot hold, such as 1/3. The solver then decides the guard from the
closed stages, which determine its variables.

Stage policies:
 - require-confirm: wait for the user to confirm the stage.
 - skip-if-implied: if each unassigned variable of the stage is implied, set it to its implied
   value, so that the pipeline walk does not stop at the stage. Without this policy, the user
   accepts an implied value by assigning it.
 - auto-defaults: apply the stage's defaults when it becomes active (see above). The values are
   the user's choices, not derived ones, so settling does not apply this policy. The stage
   also has require-confirm, so it stays active until the user, having seen the defaults,
   confirms it.

Settling:
After every transition, the session settles, i.e., it derives the configuration from the user's
choices in a single pipeline walk that starts from the user's choices:
 - at each stage it reaches, it applies the stage's policies. If the stage is still open, the
   pipeline walk stops there: this is the active stage.
 - at each guard, it sets every unassigned variable of the guard to its implied value.
 - at the end, it sets the implied values of the remaining variables of skipped stages.
Within settling, "valid" and "implied" refer to the values set so far, i.e., the values of
the closed stages and the values set for skipped stages. At a stage, the user's choices and
the values already set in that stage count too. The values of the active stage count only in
the active stage itself. So a value set for a skipped stage never depends on a choice the user
is still making. Settling sets only valid values, so the theory and the configuration remain
satisfiable together. The active stage is computed this way after every transition, not
stored. An implementation may cache it, as long as the result is the same.
As a result of settling:
 - a derived value never outlives the user's choices it was derived from, because settling
   starts from the user's choices every time.
 - the variables of a skipped stage are never asked. They get values only when the closed
   stages imply them, e.g., the variables that a table determines from a single choice made
   in another branch. Such a value appears once the stage of that choice is closed.

Queries:
The solver cannot tell a chosen value from a derived one, so the session decides what to pass
to it. A query about variable x assumes:
 - the configuration of the stages before the stage of x that the pipeline walk did not skip,
   i.e., the user's choices and the values that the stages' policies set.
 - the user's other choices in the stage of x.
It never assumes a value that settling set for a skipped stage. Such a value follows from the
closed stages, which the query assumes, so leaving it out changes no answer about validity. An
explanation then names the user's choices and the tables, not a variable of a stage the user
never saw. For example, a table gives y for each value of x, and the stage of y is skipped.
The configuration has the value of y that the table gives, but a query never assumes it: an
explanation names x and the table instead. A query assumes nothing derived in the stage of x
or later, which may depend on the old value of x. As a result:
 - a derived value that depended on the old value of x does not restrict the new value.
 - a value of an earlier stage restricts later choices, whether the user chose it or a policy
   of its stage set it, and an explanation may name it.

When a session is created, it checks the pipeline:
 - the guards use only functions that z3 defines for every value: no division or remainder by
   anything but a nonzero number, no power but by a positive whole number, and no indexing of
   a string with s[i]. z3 leaves 1/0, 0**0 and "ab"[5] open, so a guard with them might not be
   decided even when its variables have values.
 - the guards of the Whens in each Choice exclude each other and cover all cases.
 - every variable of a guard whose stage may be skipped is determined by the variables of the
   closed stages before the guard.
 - every stage can be reached.
The spec has already checked that guards use only variables of earlier stages. The checks after
the first use the solver, with a time limit of their own. A check that fails, or that the
solver does not decide in time, raises SpecError, and no session is created.

Views are notified through a single "state changed" event.
"""

from dataclasses import dataclass
from fractions import Fraction
from types import MappingProxyType

import z3

from .engine import Engine, Explanation
from .spec import (_LITERALS, BoolVar, Choice, ExternalVar, NumericVar, SomeOfVar,
                   SpecError, Stage, When, _as_frozenset, _number_problem, formula_variables,
                   stages)

#: The default time limit of each startup check, in milliseconds.
CHECK_TIMEOUT_MS = 10_000

#: Why a transition was refused: the value is invalid. The result has an explanation.
INVALID = "invalid"
#: Why a transition was refused: the solver did not decide.
UNDECIDED = "undecided"
#: Why a transition was refused: the variable or stage is not the active stage's.
NOT_ACTIVE = "not in the active stage"
#: Why a transition was refused: no variable or stage has the name.
UNKNOWN = "unknown variable or stage"
#: Why a transition was refused: the value is not of the variable's kind.
NOT_A_VALUE = "not a value of the variable"
#: Why a transition was refused: the stage cannot be confirmed now.
NOT_WAITING = "not waiting for a confirmation"
#: Why a transition was refused: only a closed stage can be reopened.
NOT_CLOSED = "not a closed stage"


class GuardError(RuntimeError):
    """A guard that settling cannot decide."""


@dataclass(frozen=True)
class Result:
    """The result of a transition: accepted, or refused with a reason.

    The reason is one of INVALID, UNDECIDED, NOT_ACTIVE, UNKNOWN, NOT_A_VALUE, NOT_WAITING
    and NOT_CLOSED, with a message for the user. For INVALID, the explanation says why, if the
    solver gave one. A result is true when it is accepted.
    """

    accepted: bool
    reason: str | None = None
    message: str = ""
    explanation: Explanation | None = None

    def __bool__(self):
        return self.accepted


@dataclass(frozen=True)
class Settled:
    """What settling derives from the user's choices.

    It consists of:
     - configuration: the value of each variable that has one (sigma-bar).
     - status: the status of each stage: "closed", "active", "skipped", or "not reached"
       for the stages after the active stage. At most one stage is active.
    """

    configuration: MappingProxyType
    status: MappingProxyType


class Session:
    """The user's choices for a spec, the derived configuration, the transitions and the
    pipeline walk."""

    def __init__(self, spec, engine=None, check_timeout_ms=CHECK_TIMEOUT_MS):
        """Check the pipeline and settle the empty choices, applying the defaults of the active
        stage if it has the auto-defaults policy.

        Raise SpecError if a startup check fails or is not decided, and GuardError if settling
        the empty choices meets a guard that it cannot decide.

        Parameters
        ----------
        spec : Spec
            The spec.
        engine : Engine or None
            An engine for the spec. If None, the session builds one.
        check_timeout_ms : int
            The time limit of each startup check that uses the solver. The other checks use
            the engine's limit.
        """
        if engine is not None and engine.spec is not spec:
            raise ValueError("The engine was built for another spec.")
        self.spec = spec
        self.engine = engine if engine is not None else Engine(spec)
        # The shape of the pipeline, read once from the spec
        self._order = stages(spec.pipeline)
        self._stages = {stage.name: stage for stage in self._order}
        self._position = {stage.name: i for i, stage in enumerate(self._order)}
        self._stage_of = {name: stage.name for stage in self._order for name in stage.variables}
        self._guards = {}
        self._check_timeout_ms = check_timeout_ms
        self._check_pipeline()
        # The state, and the result of settling it
        self._confirmed, self._reopened = frozenset(), None
        self._callbacks, self._notifying = [], False
        # Defaults that are not valid are left unset, with no result to name them in
        self._sigma, self._settled, _ = self._settle_entering({}, self._confirmed, self._reopened,
                                                             None, None)

    # The state and what is derived from it

    @property
    def choices(self):
        """Return the user's choices (sigma), i.e., the values the user has set."""
        return self._sigma

    @property
    def confirmed(self):
        """Return the names of the confirmed stages."""
        return self._confirmed

    @property
    def reopened(self):
        """Return the name of the reopened stage, or None."""
        return self._reopened

    @property
    def configuration(self):
        """Return the configuration (sigma-bar): the user's choices and the derived values."""
        return self._settled.configuration

    @property
    def active(self):
        """Return the name of the active stage, or None when no stage is open."""
        return _active(self._settled)

    def status(self, stage):
        """Return the status of a stage: "closed", "active", "skipped" or "not reached".

        Parameters
        ----------
        stage : str
            The name of the stage.
        """
        self._stage(stage)
        return self._settled.status[stage]

    def settle(self):
        """Return what settling derives from the current choices, computed from scratch.

        The session keeps the result of the last settling, which this always equals.
        """
        return self._settle(self._sigma, self._confirmed, self._reopened)

    @property
    def views(self):
        """Return the views of the variables, by name (see views)."""
        # The views module imports this one, so it is imported here
        from .views import View, Views
        return Views(self, View, [v.name for v in self.spec.variables])

    @property
    def stage_views(self):
        """Return the views of the stages, by name, in the flattened order (see views)."""
        from .views import StageView, Views
        return Views(self, StageView, [s.name for s in self._order])

    def observe(self, callback):
        """Call the callback with the session after every accepted transition.

        The callbacks are called in the order they were registered. If one raises, the others
        are still called, and then the first exception is raised. The transition is kept.

        Parameters
        ----------
        callback : callable
            A function of one argument. It must not start a transition.
        """
        self._callbacks.append(callback)

    def unobserve(self, callback):
        """Stop calling a callback registered with observe."""
        self._callbacks.remove(callback)

    # Transitions

    def assign(self, name, value):
        """Set a variable of the active stage to a value, if the engine shows it as valid.

        A SomeOfVar takes a whole subset, as a frozenset, set, list or tuple. Adding one value
        to a subset the user has chosen is accepted exactly when the validity of that value shows it
        as valid, since both ask whether the value can join the other values as chosen. A
        NumericVar is judged on its number, so a number outside its bounds is invalid, with the
        bounds as the explanation. An ExternalVar takes any value except None, and only a single
        word if it is word-only.

        Parameters
        ----------
        name : str
            The name of the variable.
        value : str, int, float, bool or frozenset
            The value, as in the spec.
        """
        refused = self._check_active_variable(name)
        if refused is not None:
            return refused
        if isinstance(self.spec.variable(name), SomeOfVar):
            value = _as_frozenset(value)
        refused = self._refusal(name, value)
        if refused is not None:
            return refused
        # The value as the variable declares it, e.g., 1.0 for 1, so that its text is an option's
        sigma = {**self._sigma, name: self.spec.variable(name)._declared(value)}
        return self._change(sigma, self._confirmed, self._hold(sigma))

    def clear(self, name):
        """Unset a variable of the active stage.

        Parameters
        ----------
        name : str
            The name of the variable.
        """
        refused = self._check_active_variable(name)
        if refused is not None:
            return refused
        sigma = {n: v for n, v in self._sigma.items() if n != name}
        return self._change(sigma, self._confirmed, self._hold(sigma))

    def revert(self, stage):
        """Unset the variables and confirmations of a stage and of all stages after it.

        Parameters
        ----------
        stage : str
            The name of the stage.
        """
        if stage not in self._stages:
            return Result(False, UNKNOWN, f"The pipeline has no stage named {stage!r}.")
        position = self._position[stage]
        sigma = {n: v for n, v in self._sigma.items()
                 if self._position[self._stage_of[n]] < position}
        confirmed = frozenset(s for s in self._confirmed if self._position[s] < position)
        # A reopened stage before this one stays reopened
        reopened = self._reopened
        if reopened is not None and self._position[reopened] >= position:
            reopened = None
        return self._change(sigma, confirmed, reopened, reverted=stage)

    def reopen(self, stage):
        """Go back to a closed stage and keep its values.

        The variables and confirmations of the stages after it are unset, and so is its own
        confirmation. The stage is then the active stage until the user's choices in it change
        or the user confirms it.

        Parameters
        ----------
        stage : str
            The name of the stage.
        """
        if stage not in self._stages:
            return Result(False, UNKNOWN, f"The pipeline has no stage named {stage!r}.")
        if self.status(stage) != "closed":
            return Result(False, NOT_CLOSED, f"Stage {stage!r} is {self.status(stage)}, so it "
                                             f"cannot be reopened.")
        position = self._position[stage]
        sigma = {n: v for n, v in self._sigma.items()
                 if self._position[self._stage_of[n]] <= position}
        confirmed = frozenset(s for s in self._confirmed if self._position[s] < position)
        return self._change(sigma, confirmed, stage)

    def confirm(self, stage):
        """Mark the active stage as confirmed.

        Only a stage whose variables all have values can be confirmed, and only if it has the
        require-confirm policy or is the reopened stage. Confirming the reopened stage lets the
        pipeline walk go on; the confirmation is recorded only for require-confirm.

        Parameters
        ----------
        stage : str
            The name of the stage.
        """
        if stage not in self._stages:
            return Result(False, UNKNOWN, f"The pipeline has no stage named {stage!r}.")
        if stage != self.active:
            return Result(False, NOT_ACTIVE, f"Stage {stage!r} is not the active stage.")
        required = "require-confirm" in self._stages[stage].policy
        if not required and stage != self._reopened:
            return Result(False, NOT_WAITING, f"Stage {stage!r} does not need a confirmation.")
        missing = [n for n in self._stages[stage].variables if n not in self.configuration]
        if missing:
            return Result(False, NOT_WAITING, f"Stage {stage!r} has variables without values: "
                                              f"{', '.join(missing)}.")
        confirmed = self._confirmed | {stage} if required else self._confirmed
        return self._change(self._sigma, confirmed, None)

    def apply_defaults(self, stage):
        """Set each unassigned variable of the active stage that has a default to it, if valid.

        The defaults are checked one at a time, in the order of the stage's variables, each as
        assign would check it, given the defaults applied before it. The values become the
        user's choices. A default that is not valid, or that the solver does not decide, is
        left unset and named in the result's message.

        Parameters
        ----------
        stage : str
            The name of the stage.
        """
        if stage not in self._stages:
            return Result(False, UNKNOWN, f"The pipeline has no stage named {stage!r}.")
        if stage != self.active:
            return Result(False, NOT_ACTIVE, f"Stage {stage!r} is not the active stage.")
        sigma, left = self._defaults(stage, self._sigma, self._settled)
        return self._change(sigma, self._confirmed, self._hold(sigma), left=left)

    # Queries for the views

    def assumptions(self, name):
        """Return the values that a query about a variable assumes.

        These are the configuration of the stages before the variable's stage that were not
        skipped, and the user's other choices in the variable's stage (see Queries in the
        module's description). A variable that is in no stage counts as being after every
        stage.

        Parameters
        ----------
        name : str
            The name of the variable.
        """
        self.spec.variable(name)
        return self._assumed(self._settled, self._sigma, name)

    def valid(self, name, value):
        """Return True if a variable can take a value, False if it cannot, and None if the
        solver does not decide. See Engine.valid.

        Parameters
        ----------
        name : str
            The name of the variable.
        value : str, int, float, bool or frozenset
            The value, as in the spec. For a SomeOfVar, a whole subset or one of its values.
        """
        return self.engine.valid(self.assumptions(name), name, value)

    def validities(self, names, drafts=None):
        """Return, for each variable, which of its options are valid. See Engine.validities.

        Parameters
        ----------
        names : sequence of str
            Variables of kind OneOfVar, SomeOfVar or BoolVar.
        drafts : mapping of str to frozenset, optional
            For some SomeOfVars, the subset to judge their options against in place of their
            values, e.g., the options that a user has ticked but not applied: an option is
            valid if it can be in the subset while the other options stay in or out as the
            draft has them.
        """
        drafts = drafts or {}
        result = {}
        for name in names:
            assumed = self.assumptions(name)
            if name in drafts:
                assumed[name] = drafts[name]
            result.update(self.engine.validities(assumed, [name]))
        return result

    def implied(self, names):
        """Return the implied value of each variable that has exactly one valid value. See
        Engine.implied.

        Parameters
        ----------
        names : sequence of str
            Variables of any kind except ExternalVar.
        """
        result = {}
        for name in names:
            result.update(self.engine.implied(self.assumptions(name), [name]))
        return result

    def explain(self, name, value, draft=None):
        """Return why a variable cannot take a value, or None. See Engine.explain.

        Parameters
        ----------
        name : str
            The name of the variable.
        value : str, int, float, bool or frozenset
            The value, as in the spec. For a SomeOfVar, a whole subset or one of its values.
        draft : frozenset, optional
            For a SomeOfVar, the subset to judge one of its values against in place of its
            value, e.g., the options that a user has ticked but not applied (see validities).
        """
        assumed = self.assumptions(name)
        if draft is not None:
            assumed[name] = draft
        return self.engine.explain(assumed, name, value)

    # Transitions: helpers

    def _refusal(self, name, value):
        """Return the refusal that assign gives for a value of a variable, or None if the
        value is valid. The stage of the variable is not checked, and neither is settling, so
        assign can still be refused as undecided when settling meets a guard that the solver
        does not decide.

        The views use it to check a value before they change the state.
        """
        variable = self.spec.variable(name)
        problem, shown = _value_problem(variable, value), _shown(variable, value)
        if problem:
            return Result(False, NOT_A_VALUE, f"{name} cannot be {shown}: {problem}.")
        assumed = self.assumptions(name)
        answer = self.engine.valid(assumed, name, value)
        if answer is None:
            return Result(False, UNDECIDED, f"The solver did not decide whether {name} can be "
                                            f"{shown}.")
        if not answer:
            return Result(False, INVALID, f"{name} cannot be {shown}.",
                          self.engine.explain(assumed, name, value))
        return None

    def _hold(self, sigma):
        """Return the reopened stage if new choices leave the user's choices in it as they
        are, and None otherwise, i.e., when the hold ends."""
        stage = self._reopened
        if stage is None:
            return None
        names = self._stages[stage].variables
        new = {n: sigma[n] for n in names if n in sigma}
        old = {n: self._sigma[n] for n in names if n in self._sigma}
        return stage if new == old else None

    def _check_active_variable(self, name):
        """Return a refusal if the variable is unknown or not in the active stage, else None."""
        try:
            self.spec.variable(name)
        except KeyError:
            return Result(False, UNKNOWN, f"The spec has no variable named {name!r}.")
        if self.active is None or self._stage_of.get(name) != self.active:
            return Result(False, NOT_ACTIVE, f"Variable {name!r} is not in the active stage "
                                             f"({self.active!r}).")
        return None

    def _change(self, sigma, confirmed, reopened, reverted=None, left=()):
        """Settle new choices, confirmations and reopened stage, applying the defaults of a
        stage with the auto-defaults policy that the transition makes active. If settling
        succeeds, keep them and notify the callbacks.

        If a guard cannot be decided, the choices stay as they were and the transition is
        refused as undecided. This is the only method that changes the state, so it raises
        RuntimeError if a callback starts a transition: no transition runs inside another.

        Parameters
        ----------
        sigma : mapping
            The new choices.
        confirmed : frozenset of str
            The new confirmations.
        reopened : str or None
            The new reopened stage.
        reverted : str or None
            The stage that the transition reverts to, if it is a revert.
        left : sequence of str
            The variables whose defaults the transition did not apply, to name in the result.
        """
        if self._notifying:
            raise RuntimeError("A transition cannot change the state while the session notifies "
                               "its callbacks.")
        try:
            sigma, settled, entered_left = self._settle_entering(sigma, confirmed, reopened,
                                                                 self.active, reverted)
        except GuardError as error:
            return Result(False, UNDECIDED, str(error))
        left = [*left, *entered_left]
        self._sigma, self._confirmed, self._reopened = sigma, confirmed, reopened
        self._settled = settled
        self._notifying, errors = True, []
        try:
            for callback in list(self._callbacks):
                try:
                    callback(self)
                except Exception as error:
                    # The state has changed, so the other callbacks still get the event
                    errors.append(error)
        finally:
            self._notifying = False
        if errors:
            raise errors[0]
        if left:
            return Result(True, message=f"Defaults not applied, since they are not valid or not "
                                        f"decided: {', '.join(left)}.")
        return Result(True)

    def _settle_entering(self, sigma, confirmed, reopened, before, reverted):
        """Return the choices, what settling derives from them, and the variables whose
        defaults were not applied, after applying the defaults of the active stage if the
        transition makes it active and it has the auto-defaults policy. A revert to the stage or
        to an earlier stage makes it active anew, since it unsets the stage's variables.

        Parameters
        ----------
        sigma : mapping
            The new choices.
        confirmed : frozenset of str
            The new confirmations.
        reopened : str or None
            The new reopened stage.
        before : str or None
            The active stage before the transition.
        reverted : str or None
            The stage that the transition reverts to, if it is a revert.
        """
        sigma = MappingProxyType(dict(sigma))
        settled = self._settle(sigma, confirmed, reopened)
        active = _active(settled)
        if (active is None or active == reopened
                or "auto-defaults" not in self._stages[active].policy):
            return sigma, settled, []
        cleared = reverted is not None and self._position[reverted] <= self._position[active]
        if active == before and not cleared:
            return sigma, settled, []
        new, left = self._defaults(active, sigma, settled)
        if new == sigma:
            return sigma, settled, left
        # The stage has require-confirm, so it stays the active stage
        new = MappingProxyType(new)
        return new, self._settle(new, confirmed, reopened), left

    def _defaults(self, stage, sigma, settled):
        """Return the choices with the valid defaults of a stage applied, and the variables
        whose defaults are not valid or not decided.

        Each default is checked as assign would check it, given the defaults applied before
        it.

        Parameters
        ----------
        stage : str
            The name of the stage, the active stage of settled.
        sigma : mapping
            The choices.
        settled : Settled
            What settling derives from the choices.
        """
        sigma, left = dict(sigma), []
        for name in self._stages[stage].variables:
            default = self.spec.variable(name).default
            if name in sigma or default is None:
                continue
            if self.engine.valid(self._assumed(settled, sigma, name), name, default) is True:
                sigma[name] = default
            else:
                left.append(name)
        return sigma, left

    def _assumed(self, settled, sigma, name):
        """Return the values that a query about a variable assumes, given choices and what
        settling derives from them (see assumptions)."""
        stage = self._stage_of.get(name)
        position = self._position[stage] if stage is not None else len(self._order)
        assumed = {n: settled.configuration[n] for before in self._order[:position]
                   if settled.status[before.name] != "skipped"
                   for n in before.variables if n in settled.configuration}
        if stage is not None:
            assumed.update((n, sigma[n]) for n in self._stages[stage].variables if n in sigma)
        return assumed

    # Settling

    def _settle(self, sigma, confirmed, reopened):
        """Return what settling derives from the user's choices, confirmations and reopened
        stage."""
        settling = _SettlingState(sigma, confirmed, reopened)
        self._visit(self.spec.pipeline, settling)
        configuration = {**settling.known, **settling.current}
        # The end step reads the closed stages only, not the active one
        remaining = [n for s in self._order if settling.status.get(s.name) == "skipped"
                     for n in s.variables if n not in settling.known
                     and not isinstance(self.spec.variable(n), ExternalVar)]
        if remaining:
            configuration.update(self.engine.implied(settling.known, remaining))
        for stage in self._order:
            settling.status.setdefault(stage.name, "not reached")
        return Settled(MappingProxyType(configuration), MappingProxyType(settling.status))

    def _visit(self, pipeline, settling):
        """Visit the nodes of a pipeline in order, i.e., the pipeline walk of settling.

        Return the name of the active stage, or None if the pipeline has none.
        """
        for node in pipeline:
            if isinstance(node, Stage):
                values = self._apply_policies(node, settling.sigma, settling.known)
                missing = [n for n in node.variables if n not in values]
                if missing or node.name == settling.reopened or (
                        "require-confirm" in node.policy and node.name not in settling.confirmed):
                    settling.status[node.name] = "active"
                    settling.current.update(values)
                    return node.name
                settling.status[node.name] = "closed"
                settling.known.update(values)
                continue
            whens = node.whens if isinstance(node, Choice) else (node,)
            for i, when in enumerate(whens):
                if not self._holds(when, settling):
                    settling.status.update((s.name, "skipped") for s in stages(when.pipeline))
                    continue
                # The other Whens of a Choice do not hold (startup check), so their stages are
                # skipped whichever order the Choice lists them in
                for other in whens[i + 1:]:
                    settling.status.update((s.name, "skipped") for s in stages(other.pipeline))
                active = self._visit(when.pipeline, settling)
                if active is not None:
                    return active
                break
        return None

    def _apply_policies(self, stage, sigma, known):
        """Return the values of a stage: the user's choices and what its policies set."""
        values = {n: sigma[n] for n in stage.variables if n in sigma}
        if "skip-if-implied" in stage.policy:
            unassigned = [n for n in stage.variables if n not in values]
            if unassigned and not any(isinstance(self.spec.variable(n), ExternalVar)
                                      for n in unassigned):
                implied = self.engine.implied({**known, **values}, unassigned)
                if len(implied) == len(unassigned):
                    values.update(implied)
        return values

    def _holds(self, when, settling):
        """Return True if the guard of a When holds, given the values set so far.

        The guard's unassigned variables get their implied values first, and the values are
        substituted. If a variable still has no value, e.g., a real number that a float cannot
        hold, or if simplifying leaves the guard open, the solver decides it from the values set
        so far: the guard holds if its negation is impossible, and fails if it is impossible
        itself. Raise GuardError if the solver decides neither.
        """
        guard, names = self._guards[id(when)]
        known = settling.known
        missing = [n for n in names if n not in known]
        if missing:
            implied = self.engine.implied(known, missing)
            known.update(implied)
            missing = [n for n in missing if n not in implied]
        if not missing:
            pairs = [(self.spec.variable(n), _literal(self.spec.variable(n), known[n]))
                     for n in names]
            guard = z3.simplify(z3.substitute(guard, *pairs)) if pairs else z3.simplify(guard)
            if z3.is_true(guard) or z3.is_false(guard):
                return z3.is_true(guard)
        if self.engine.satisfiable(known, [z3.Not(guard)]) is False:
            return True
        if self.engine.satisfiable(known, [guard]) is False:
            return False
        raise GuardError(f"The guard {when.guard} cannot be decided: the solver decides "
                         f"neither it nor its negation.")

    # Startup checks

    def _check_pipeline(self):
        """Check that the guards of each Choice exclude each other and cover all cases, that
        every guard variable is determined, and that every stage can be reached."""
        nodes, stage_paths = [], {}
        self._collect(self.spec.pipeline, (), (), nodes, stage_paths)
        for node, path, _, first in nodes:
            if isinstance(node, Choice):
                self._check_choice(node, path, first)
        try:
            for node, path, whens, first in nodes:
                self._check_determined(node, path, whens, first, stage_paths)
        finally:
            # Only the startup checks ask whether a variable is determined
            self.engine.discard_determined()
        for stage in self._order:
            path = stage_paths[stage.name][0]
            answer = self.engine.satisfiable({}, list(path), self._check_timeout_ms)
            where = f"stage {stage.name!r} can be reached"
            if answer is None:
                self._undecided(where)
            elif not answer:
                cause = (f"its path condition {_conjunction(path)} contradicts the theory"
                         if path else "the theory has no solution")
                raise SpecError(f"Startup check failed ({where}): {cause}.")

    def _collect(self, pipeline, path, whens, nodes, stage_paths):
        """Record, for each When and Choice, its path condition, the Whens above it and the
        position of its first stage, and the same for each stage. Normalize the guards."""
        for node in pipeline:
            if isinstance(node, Stage):
                stage_paths[node.name] = (path, whens)
                continue
            first = self._position[stages([node])[0].name]
            nodes.append((node, path, whens, first))
            for when in (node.whens if isinstance(node, Choice) else (node,)):
                guard = self.spec.normalize(when.guard)
                _check_functions(when.guard, guard)
                self._guards[id(when)] = (guard, sorted(formula_variables(guard)))
                self._collect(when.pipeline, path + (when.guard,), whens + (id(when),), nodes,
                              stage_paths)

    def _check_choice(self, choice, path, first):
        """Raise SpecError unless the guards of a Choice exclude each other and cover all cases
        where the Choice is reached."""
        guards = [when.guard for when in choice.whens]
        where = f"the Choice before stage {self._order[first].name!r}"
        for i, one in enumerate(guards):
            for other in guards[i + 1:]:
                answer = self.engine.satisfiable({}, list(path) + [one, other],
                                                 self._check_timeout_ms)
                check = "the guards of a Choice exclude each other"
                if answer is None:
                    self._undecided(f"{check}, {where}")
                elif answer:
                    raise SpecError(f"Startup check failed ({check}): in {where}, the guards "
                                    f"{one} and {other} can hold together.")
        answer = self.engine.satisfiable({}, list(path) + [z3.Not(z3.Or(guards))],
                                         self._check_timeout_ms)
        check = "the guards of a Choice cover all cases"
        if answer is None:
            self._undecided(f"{check}, {where}")
        elif answer:
            raise SpecError(f"Startup check failed ({check}): in {where}, none of the guards "
                            f"{'; '.join(str(g) for g in guards)} holds in some cases.")

    def _check_determined(self, node, path, whens, first, stage_paths):
        """Raise SpecError unless each variable of the node's guards has one value wherever the
        node is reached, given the values of the closed stages before it.

        A variable whose stage is on every path to the node is determined, since its stage is
        closed when the node is reached. For the others, the engine compares two
        configurations that agree on the stages before the node that were on the path.
        """
        agreements = [(_conjunction(stage_paths[s.name][0]), s.variables)
                      for s in self._order[:first]]
        check = "every guard variable is determined"
        for when in (node.whens if isinstance(node, Choice) else (node,)):
            for name in self._guards[id(when)][1]:
                stage = self._stage_of[name]
                if set(stage_paths[stage][1]) <= set(whens):
                    continue
                answer, values = self.engine.determined(list(path), agreements, name,
                                                        self._check_timeout_ms)
                where = f"variable {name!r} of the guard {when.guard}"
                if answer is None:
                    self._undecided(f"{check}, {where}")
                elif not answer:
                    raise SpecError(
                        f"Startup check failed ({check}): the guard {when.guard} uses variable "
                        f"{name!r} of stage {stage!r}, which may be skipped, and the stages "
                        f"before the guard do not determine it: it can be {values[0]!r} or "
                        f"{values[1]!r}.")

    def _undecided(self, check):
        """Raise SpecError for a startup check that the solver did not decide in time."""
        raise SpecError(f"Startup check not decided ({check}): the solver gave no answer within "
                        f"{self._check_timeout_ms} ms.")

    def _stage(self, name):
        """Return the stage with the given name, or raise KeyError."""
        try:
            return self._stages[name]
        except KeyError:
            raise KeyError(f"The pipeline has no stage named {name!r}.") from None


class _SettlingState:
    """The state of one settling during its pipeline walk. Discarded after it.

    It consists of:
     - sigma, confirmed and reopened: the user's choices, confirmations and reopened stage
       being settled.
     - known: the values of the closed stages and those set for skipped stages so far.
     - current: the values of the active stage.
     - status: the status of each stage reached or skipped so far.
    """

    def __init__(self, sigma, confirmed, reopened):
        self.sigma, self.confirmed, self.reopened = sigma, confirmed, reopened
        self.known, self.current, self.status = {}, {}, {}


def _value_problem(variable, value):
    """Return why a value cannot be assigned to a variable, or None if it can be judged."""
    if value is None:
        return "None is not a value"
    if isinstance(variable, NumericVar):
        return _number_problem(variable.type, value)
    return variable._value_problem(value)


def _shown(variable, value):
    """Return a value as a message shows it after "cannot be": its repr, except for a set of a
    SomeOfVar, which is shown in words, e.g., "empty", "'a' alone" or "'a', 'c' and 'd'
    together". Its elements are in the order of the variable's values, then any others, so the
    text does not depend on the order in which a frozenset keeps its elements."""
    if isinstance(variable, SomeOfVar) and isinstance(value, frozenset):
        known = [v for v in variable.values if v in value]
        others = sorted((v for v in value if v not in variable.values), key=repr)
        texts = [repr(v) for v in known + others]
        if not texts:
            return "empty"
        if len(texts) == 1:
            return f"{texts[0]} alone"
        return f"{', '.join(texts[:-1])} and {texts[-1]} together"
    return repr(value)


def _active(settled):
    """Return the name of the active stage of a settling, or None when no stage is open."""
    return next((name for name, status in settled.status.items() if status == "active"), None)


def _literal(variable, value):
    """Return the z3 literal of a variable's value, e.g., a set literal for a SomeOfVar."""
    if isinstance(variable, BoolVar):
        return z3.BoolVal(value)
    if isinstance(variable, NumericVar):
        return z3.IntVal(value) if variable.type == "int" else z3.RealVal(value)
    if isinstance(variable, SomeOfVar):
        elements = z3.EmptySet(variable.sort().domain())
        for element in value:
            elements = z3.SetAdd(elements, _LITERALS[variable.type](element))
        return elements
    return _LITERALS[variable.type](value)


def _conjunction(formulas):
    """Return the And of formulas, a single formula itself, or true for none."""
    if not formulas:
        return z3.BoolVal(True)
    return formulas[0] if len(formulas) == 1 else z3.And(formulas)


def _check_functions(written, guard):
    """Raise SpecError if a guard applies a function that z3 leaves open for some values.

    These are a division or remainder by anything but a nonzero number, a power by anything but
    a positive whole number, and indexing a string or sequence with s[i]. For example, z3 leaves
    1/0 == 5 open: neither it nor its negation can be ruled out.
    """
    seen, todo = set(), [guard]
    while todo:
        term = todo.pop()
        if term.get_id() in seen:
            continue
        seen.add(term.get_id())
        todo.extend(term.children())
        if not z3.is_app(term):
            continue
        kind, problem = term.decl().kind(), None
        if kind in (z3.Z3_OP_DIV, z3.Z3_OP_IDIV, z3.Z3_OP_MOD, z3.Z3_OP_REM):
            divisor = _number(term.arg(1))
            if divisor is None or divisor == 0:
                problem = f"divides by {term.arg(1)}, which can be zero"
        elif kind == z3.Z3_OP_POWER:
            exponent = _number(term.arg(1))
            if exponent is None or exponent <= 0 or exponent.denominator != 1:
                problem = f"raises to the power {term.arg(1)}, which is not a positive whole number"
        elif kind == z3.Z3_OP_SEQ_NTH:
            problem = "indexes a string with s[i], which is open outside it; use SubString"
        if problem:
            raise SpecError(f"Startup check failed (guards use only functions that z3 defines "
                            f"for every value): the guard {written} {problem}.")


def _number(term):
    """Return the value of a term that simplifies to a number, as a Fraction, or None."""
    term = z3.simplify(term)
    if z3.is_int_value(term):
        return Fraction(term.as_long())
    if z3.is_rational_value(term):
        return term.as_fraction()
    return None
