"""Views of a session, i.e., what a frontend shows of a session and how it changes it.

session.views[name] returns the View of a variable, and session.stage_views[name] returns the
StageView of a stage. A View offers:
 - value: read from the configuration (see session). Setting it assigns the variable, and
   setting it to None clears the variable. A refused value raises Refused.
 - options, valid_options, validities, implied and explain(option): the session's answers about
   the variable. Each assumes what a query about the variable assumes (see session).
 - check(value): the result that apply(value) would give, without changing the session,
   except that apply can still be refused as undecided if settling meets a guard that the
   solver does not decide.
 - apply(value) and change(text): set the variable as a frontend does, and return the result
   instead of raising. change parses the text with the view's codec first. Like assign, both
   set only a variable of the active stage.
 - display(): what the view shows, as plain data.
 - observe(callback): call the callback with a new display after every accepted transition.
   Observers only update what a frontend shows. They do not change the session.
A StageView offers the status of its stage, the buttons that apply to it, which call
apply_defaults, revert, reopen or confirm of the session, display() and observe(callback).

The Codec of a view converts between the variable's values and text, i.e., it parses what a
user entered and shows a value as text. Each kind of variable has its own rules (see Codec).

What a view shows depends on the status of the variable's stage:
 - active or closed: the value and the validity of each option. In a closed stage, the
   validities are those the user would see after reopening it, since a query about a
   variable assumes the same values in both cases.
 - not reached: the status only. Its variables cannot be set yet, so their validities are not
   computed.
 - skipped: nothing, i.e., the view is hidden. Its value in the configuration, if it has one,
   is still available.
Every change of the state is a transition, and every accepted transition sends the session's
"state changed" event. On that event, each observed view computes what it shows from scratch,
and it keeps nothing from one event to the next.

To change a value of a closed stage, the user reopens the stage (its button), which keeps
its values, and then changes the value. The stages after it lose their values. The reopened
stage stays active until the user's choices in it change or the user confirms it.

A SomeOfVar is edited as a draft, i.e., the options that the user has ticked but not applied.
The draft belongs to the frontend. The validity of an option guides the draft: can the option
be among the chosen values, with the other options in or out as the draft has them (see
display(draft))? check(draft) says whether the draft can be applied and why not, and
apply(draft) assigns the whole set at once. A frontend drops a draft when the variable's value
changes, or when its stage is no longer active.

The views import no user-interface library. A display is plain data, and change and apply
take text or values, so any frontend can use them, e.g., widgets in a notebook, a terminal
program, a web page or a script. Views keep no state of their own: each lookup in
session.views returns a new view, and the observers are callbacks of the session. So two views
of the same variable always agree, and they are equal.
"""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

from .session import NOT_A_VALUE, NOT_ACTIVE, Result
from .spec import BoolVar, ExternalVar, NumericVar, OneOfVar, SomeOfVar, _as_frozenset, stages


class Refused(ValueError):
    """A value that the session refused to assign. The result says why."""

    def __init__(self, result, text):
        super().__init__(text)
        self.result = result


@dataclass(frozen=True)
class Option:
    """An option of a variable as a view shows it.

    It consists of the value, as in the spec, its text, str(value), and its validity: True if
    it is valid, False if it is not, and None if the solver did not decide.
    """

    value: object
    text: str
    valid: bool | None


@dataclass(frozen=True)
class Display:
    """What the view of a variable shows for one state of the session.

    It consists of:
     - name and label: those of the variable.
     - stage and status: the name of the variable's stage and the stage's status, or None for a
       variable in no stage.
     - hidden: True if the stage is skipped.
     - editable: True if apply and change can set the variable, i.e., its stage is active.
     - value and text: the value in the configuration, or None, and its text ("" for None).
     - options: the options with their validities, if the stage is active or closed.
       Otherwise empty.
    """

    name: str
    label: str | None
    stage: str | None
    status: str | None
    hidden: bool
    editable: bool
    value: object
    text: str
    options: tuple


@dataclass(frozen=True)
class StageDisplay:
    """What the view of a stage shows for one state of the session.

    It consists of:
     - name and status: those of the stage.
     - hidden: True if the stage is skipped.
     - buttons: the names of the StageView's methods that apply now, among apply_defaults,
       revert, reopen and confirm.
    """

    name: str
    status: str
    hidden: bool
    buttons: tuple


class Codec:
    """The conversion between the values of a variable and text.

    The text of a value, by kind of variable:
     - OneOfVar, BoolVar, NumericVar and ExternalVar: str(value), e.g., "4", "0.5" or "True".
     - SomeOfVar: the texts of its elements, in the order of the variable's values, joined by
       its separator, e.g., "energy%mass". A SomeOfVar without a separator has no text form:
       its elements are shown separated by commas, and parse refuses text.
    Parsing reads text back:
     - OneOfVar and BoolVar: the text of one of the options, exactly.
     - NumericVar: an integer, e.g., "-3" or "+3", for the type "int", and any finite number,
       e.g., "1e-3", for the type "real". Spaces around the number are ignored.
     - ExternalVar: the text itself. A word-only ExternalVar takes only a single word of
       letters, digits, underscores and slashes.
     - SomeOfVar: the texts of its elements joined by the separator (see SomeOfVar.parse).
    The empty text means no value, except for a SomeOfVar, where it is the empty set.
    """

    def __init__(self, variable):
        self.variable = variable

    def render(self, value):
        """Return the text of a value, or "" for None.

        Parameters
        ----------
        value : str, int, float, bool, frozenset or None
            A value of the variable, as in the spec.
        """
        if value is None:
            return ""
        variable = self.variable
        if isinstance(variable, SomeOfVar):
            separator = ", " if variable.separator is None else variable.separator
            return separator.join(str(v) for v in variable.values if v in value)
        return str(value)

    def parse(self, text):
        """Return the value that a text names, or None for the empty text.

        Raise ValueError, with a message for the user, if the text names no value.

        Parameters
        ----------
        text : str
            The text, e.g., as a user entered it.
        """
        variable = self.variable
        if isinstance(variable, SomeOfVar):
            values, unknown = variable.parse(text)
            if unknown:
                names = ", ".join(repr(part) for part in unknown)
                verb = "is not one of" if len(unknown) == 1 else "are not among"
                raise ValueError(f"{variable.name} cannot be {text!r}: {names} {verb} its "
                                 f"values.")
            return values
        if isinstance(variable, NumericVar):
            text = text.strip()
        if text == "":
            return None
        problem = None
        if isinstance(variable, (OneOfVar, BoolVar)):
            for option in _options(variable):
                if str(option) == text:
                    return option
            problem = "it is not the text of one of its values"
        elif isinstance(variable, NumericVar) and variable.type == "int":
            problem = "it is not an integer"
            if re.fullmatch(r"[-+]?[0-9]+", text):
                try:
                    return int(text)
                except ValueError:
                    # Python refuses to read integers of more than a few thousand digits
                    problem = "it has too many digits"
        elif isinstance(variable, NumericVar):
            try:
                number = float(text)
            except ValueError:
                number = math.nan
            if math.isfinite(number):
                return number
            problem = "it is not a real number"
        else:
            problem = variable._value_problem(text)
            if problem is None:
                return text
        raise ValueError(f"{variable.name} cannot be {text!r}: {problem}.")


class _Observed:
    """What the views of variables and stages share: the session, observe and unobserve, and
    equality. Two views are equal if they are views of the same variable, or the same stage,
    of the same session."""

    def __init__(self, session):
        self.session = session

    def __eq__(self, other):
        return (type(other) is type(self) and other.session is self.session
                and other.name == self.name)

    def __hash__(self):
        return hash((type(self), id(self.session), self.name))

    def display(self):
        """Return what the view shows now."""
        raise NotImplementedError

    def observe(self, callback):
        """Call the callback with a new display after every accepted transition.

        Parameters
        ----------
        callback : callable
            A function of one argument, the display. It must not change the session.
        """
        self.session.observe(_Observer(type(self), self.name, callback))

    def unobserve(self, callback):
        """Stop calling a callback registered with observe, for this view's name."""
        self.session.unobserve(_Observer(type(self), self.name, callback))


@dataclass(frozen=True)
class _Observer:
    """A callback of the session that calls an observer of a view with a new display.

    It holds the kind of view and the name, not the view, so that the session does not refer
    to itself through its observers. Two observers with the same parts are equal, so that
    unobserve finds the one that observe registered.
    """

    make: type
    name: str
    callback: object

    def __call__(self, session):
        self.callback(self.make(session, self.name).display())


class Views(Mapping):
    """The views of a session's variables or stages, by name.

    Each lookup returns a new view. A view keeps no state, so two views of the same name
    always agree, and they are equal. The mapping and its views keep the session alive, while
    the session keeps none of them, so a session that is no longer used is freed at once,
    unless an observer's callback refers to one of its views or to the session, e.g., the
    method of a widget that holds its view. Such a session is freed only by Python's cycle
    collector.
    """

    def __init__(self, session, make, names):
        """Create the mapping, as session.views and session.stage_views do.

        Parameters
        ----------
        session : Session
            The session.
        make : type
            View or StageView.
        names : sequence of str
            The names of the variables or stages, in their order.
        """
        self._session, self._make, self._names = session, make, tuple(names)

    def __getitem__(self, name):
        if name not in self._names:
            raise KeyError(name)
        return self._make(self._session, name)

    def __iter__(self):
        return iter(self._names)

    def __len__(self):
        return len(self._names)


class View(_Observed):
    """The view of one variable of a session."""

    def __init__(self, session, name):
        """Create the view of a variable, as session.views[name] does.

        Parameters
        ----------
        session : Session
            The session.
        name : str
            The name of the variable.
        """
        super().__init__(session)
        self.name = name
        self.variable = session.spec.variable(name)
        self.codec = Codec(self.variable)
        stage = next((s for s in stages(session.spec.pipeline) if name in s.variables), None)
        #: The name of the variable's stage, or None for a variable in no stage.
        self.stage = None if stage is None else stage.name

    # The session's answers about the variable

    @property
    def value(self):
        """Return the value in the configuration, or None.

        Setting it assigns a value, and setting it to None clears the variable. Both raise
        Refused if the session refuses, e.g., for a variable outside the active stage.
        """
        return self.session.configuration.get(self.name)

    @value.setter
    def value(self, value):
        session = self.session
        result = session.clear(self.name) if value is None else session.assign(self.name, value)
        if not result:
            raise Refused(result, describe(session, result))

    @property
    def status(self):
        """Return the status of the variable's stage, or None for a variable in no stage."""
        return None if self.stage is None else self.session.status(self.stage)

    @property
    def options(self):
        """Return the options: the values of a OneOfVar or SomeOfVar, (True, False) for a
        BoolVar, and () for the other kinds."""
        return _options(self.variable)

    @property
    def validities(self):
        """Return the validity of each option: True, False, or None if the solver did not
        decide. For a SomeOfVar, an option is valid if it can be among the chosen values."""
        if not self.options:
            return {}
        return self.session.validities([self.name])[self.name]

    @property
    def valid_options(self):
        """Return the valid options, in their order."""
        validities = self.validities
        return [option for option in self.options if validities[option] is True]

    @property
    def implied(self):
        """Return the implied value, i.e., the only valid value, or None if there is no such
        value or the variable is an ExternalVar."""
        if isinstance(self.variable, ExternalVar):
            return None
        return self.session.implied([self.name]).get(self.name)

    def explain(self, option, draft=None):
        """Return why the variable cannot take a value, or None. See Session.explain.

        Parameters
        ----------
        option : str, int, float, bool or frozenset
            The value, as in the spec. For a SomeOfVar, a whole set or one of its values.
        draft : frozenset, optional
            For a SomeOfVar, the options that a frontend has ticked but not applied, which
            the explanation then assumes, as display(draft) does for the validities.
        """
        return self.session.explain(self.name, option, draft)

    # Changes from a frontend

    def check(self, value, reopened=False):
        """Return the result that apply(value) would give, without changing the session.

        Settling is not run, so apply can still be refused as undecided when it meets a guard
        that the solver does not decide.

        Parameters
        ----------
        value : str, int, float, bool, frozenset or None
            The value, as in the spec. For a SomeOfVar, a whole set, e.g., a draft.
        reopened : bool
            True to check a variable of a closed stage as apply would once the stage is
            reopened, e.g., before asking the user whether to reopen it. The answer is the
            same before and after reopening, since a query assumes only the stages before the
            variable's stage and the other choices in its stage, which reopening keeps.
        """
        status = self.status
        if status is None:
            return Result(False, NOT_ACTIVE, f"Variable {self.name!r} is in no stage, so it "
                                             f"cannot be set.")
        if status == "closed" and not reopened:
            return Result(False, NOT_ACTIVE, f"Variable {self.name!r} cannot be set now: its "
                                             f"stage {self.stage!r} is closed. Reopen it first.")
        if status not in ("active", "closed"):
            return Result(False, NOT_ACTIVE, f"Variable {self.name!r} cannot be set now: its "
                                             f"stage {self.stage!r} is {status}.")
        if value is None:
            return Result(True)
        if isinstance(self.variable, SomeOfVar):
            value = _as_frozenset(value)
        refused = self.session._refusal(self.name, value)
        return Result(True) if refused is None else refused

    def apply(self, value):
        """Set the variable of the active stage to a value, or clear it for None, and return
        the result. This is assign or clear, for a frontend.

        Parameters
        ----------
        value : str, int, float, bool, frozenset or None
            The value, as in the spec. For a SomeOfVar, a whole set, e.g., a draft.
        """
        if self.status != "active":
            return self.check(value)
        if value is None:
            return self.session.clear(self.name)
        return self.session.assign(self.name, value)

    def change(self, text):
        """Set the variable from text that a user entered, and return the result.

        This is the change handler of a frontend. The codec parses the text, and the value is
        applied (see apply). A text that names no value is refused as not a value of the
        variable, with the codec's message. None means no value, and so does the empty text,
        except for a SomeOfVar, where it is the empty set (see Codec).

        Parameters
        ----------
        text : str or None
            The text.
        """
        try:
            value = None if text is None else self.codec.parse(text)
        except ValueError as error:
            return Result(False, NOT_A_VALUE, str(error))
        return self.apply(value)

    def display(self, draft=None):
        """Return what the view shows now (see Display).

        Parameters
        ----------
        draft : frozenset, optional
            For a SomeOfVar, the options that a frontend has ticked but not applied. The
            validities of the options are then those of the draft (see Session.validities).
        """
        status = self.status
        options = ()
        if status in ("active", "closed") and self.options:
            validities = (self.validities if draft is None else
                          self.session.validities([self.name], {self.name: draft})[self.name])
            options = tuple(Option(o, str(o), validities[o]) for o in self.options)
        value = self.value
        return Display(self.name, self.variable.label, self.stage, status, status == "skipped",
                       status == "active", value, self.codec.render(value), options)


class StageView(_Observed):
    """The view of one stage of a session."""

    def __init__(self, session, name):
        """Create the view of a stage, as session.stage_views[name] does.

        Parameters
        ----------
        session : Session
            The session.
        name : str
            The name of the stage.
        """
        super().__init__(session)
        stage = next(s for s in stages(session.spec.pipeline) if s.name == name)
        self.name = name
        #: The names of the stage's variables.
        self.variables = stage.variables
        #: The policy of the stage.
        self.policy = stage.policy

    @property
    def status(self):
        """Return the status of the stage: "closed", "active", "skipped" or "not reached"."""
        return self.session.status(self.name)

    @property
    def buttons(self):
        """Return the names of the methods that apply now, among apply_defaults, revert,
        reopen and confirm.

        To the active stage: apply_defaults if one of its variables has a default, revert once
        it has a choice, and confirm if it has the require-confirm policy or is the reopened
        stage. To a closed stage: reopen.
        """
        session, status = self.session, self.status
        if status == "closed":
            return ("reopen",)
        if status != "active":
            return ()
        buttons = []
        if any(session.spec.variable(n).default is not None for n in self.variables):
            buttons.append("apply_defaults")
        if any(n in session.choices for n in self.variables):
            buttons.append("revert")
        if "require-confirm" in self.policy or session.reopened == self.name:
            buttons.append("confirm")
        return tuple(buttons)

    def apply_defaults(self):
        """Apply the defaults of the stage, and return the result. See Session.apply_defaults."""
        return self.session.apply_defaults(self.name)

    def revert(self):
        """Revert the stage, and return the result. See Session.revert."""
        return self.session.revert(self.name)

    def reopen(self):
        """Reopen the stage, which keeps its values, and return the result. See
        Session.reopen."""
        return self.session.reopen(self.name)

    def confirm(self):
        """Confirm the stage, and return the result. See Session.confirm."""
        return self.session.confirm(self.name)

    def display(self):
        """Return what the view shows now (see StageDisplay)."""
        status = self.status
        return StageDisplay(self.name, status, status == "skipped", self.buttons)


def describe(session, result, assumed=None):
    """Return the text that a frontend shows for a result.

    The text is the result's message. For a value that is invalid, it also says what excludes
    the value, as the explanation names it: the constraints, by their messages (or their names
    if they have none), the tables, the bounds and the values clauses of the theory, and the
    values of the other variables. For example: "level cannot be 'high'. It is excluded by: a
    simple model has a low level; mode = simple."

    Parameters
    ----------
    session : Session
        The session that gave the result.
    result : Result
        The result of a transition, or of View.check.
    assumed : mapping of str to value, optional
        The values that the explanation assumed in place of the configuration's, e.g., the
        options ticked but not applied (see VariableView.explain); they are named instead.
    """
    explanation = result.explanation
    if explanation is None:
        return result.message
    # A message that ends with a period gets its period from the text
    messages = {c.name: c.message.rstrip(".") for c in session.spec.constraints}
    parts = []
    for kind, name in sorted(explanation.assertions):
        if kind == "constraint":
            parts.append(messages.get(name) or f"constraint {name!r}")
        elif kind == "table":
            parts.append(f"table {name!r}")
        elif kind == "bounds":
            parts.append(f"the bounds of {name}")
        else:
            parts.append(f"the values of {name}")
    assumed = assumed or {}
    for name in sorted(explanation.variables):
        value = assumed[name] if name in assumed else session.configuration.get(name)
        text = session.views[name].codec.render(value)
        parts.append(f"{name} = {text}")
    return f"{result.message} It is excluded by: {'; '.join(parts)}."


def _options(variable):
    """Return the options of a variable: its values, (True, False), or ()."""
    if isinstance(variable, (OneOfVar, SomeOfVar)):
        return variable.values
    if isinstance(variable, BoolVar):
        return (True, False)
    return ()
