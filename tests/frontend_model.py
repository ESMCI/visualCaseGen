"""A small model for the tests of the frontends, and helpers that drive a controller and read
its screens and widgets. It imports no toolkit and no package of the repository but ProConPy,
so the kernel's tests, which load neither, can use it; raise_widget_errors imports ipywidgets
only when it is called.

The model asks a kind; a standard kind takes a preset from a long list, and a custom kind asks
physics, shown as a dropdown, and extras (a set). Then a domain (extent, length and a name), a
build stage with room for a tool, and an output folder. The trio (trio_spec) is a stage of
three models, which TrioPresentation shows in a diagram, with presets.
"""

import importlib
import logging
import re
import types

from z3 import Implies, Or

from ProConPy.frontends.controller import ACCEPTED, NONE, REFUSED, Controller
from ProConPy.frontends.screen import (BUTTONS, DROPDOWN, OPTION_TABLE, Category, Diagram,
                                       FieldSpec, Node, Presentation, Preset, Segment)
from ProConPy.frontends.text import parse
from ProConPy.frontends.tools import Tool, ToolResult, run_subprocess
from ProConPy.kernel.session import Session
from ProConPy.kernel.spec import (Choice, Constraint, ExternalVar, Has, NumericVar, OneOfVar,
                                  SomeOfVar, Spec, Stage, When)

#: The presets of a standard model: p01 to p20.
PRESETS = tuple(f"p{i:02d}" for i in range(1, 21))


def model_spec():
    """Return the spec of the model (see the module's description)."""
    kind = OneOfVar("kind", ("standard", "custom"))
    preset = OneOfVar("preset", PRESETS)
    physics = OneOfVar("physics", ("simple", "complex"))
    extras = SomeOfVar("extras", ("heat", "energy", "mass"), separator="+")
    extent = OneOfVar("extent", ("whole", "part"))
    length = NumericVar("length", "real", label="length of the domain")
    name = ExternalVar("name", word_only=True)
    folder = ExternalVar("folder", label="output folder")
    constraints = [
        Constraint("energy or mass", Or(Has(extras, "energy"), Has(extras, "mass")),
                   "The extras include energy or mass."),
        Constraint("whole is long", Implies(extent == "whole", length == 360.0),
                   "A whole domain is 360 long."),
        Constraint("p13 is complex", preset != "p13", "Preset p13 is retired."),
    ]
    pipeline = [
        Stage("Kind", ["kind"]),
        Choice([When(kind == "standard", [Stage("Preset", ["preset"])]),
                When(kind == "custom", [Stage("Physics", ["physics"]),
                                        Stage("Extras", ["extras"])])]),
        Stage("Domain", ["extent", "length", "name"]),
        Stage("Build", [], frozenset({"require-confirm"})),
        Stage("Output", ["folder"]),
    ]
    return Spec([kind, preset, physics, extras, extent, length, name, folder], constraints, [],
                pipeline)


class ModelPresentation(Presentation):
    """How the model is shown: the presets as an option table with descriptions, physics as a
    dropdown, a heading for the custom branch, and the output folder suggested from the
    name."""

    def field(self, session, name):
        return FieldSpec(kind={"preset": OPTION_TABLE, "physics": DROPDOWN}.get(name))

    def heading(self, stage):
        return {"Physics": "Custom model"}.get(stage)

    def descriptions(self, session, name):
        if name == "preset":
            return {p: f"preset number {int(p[1:])}" for p in PRESETS}
        return {}

    def suggestions(self, session, stage):
        if stage == "Output":
            return {"folder": f"/runs/{session.configuration.get('name')}"}
        return {}


class Command(Tool):
    """A tool that runs a command as a subprocess."""

    def __init__(self, command, inputs=("name",), confirms=()):
        super().__init__("command", "Command", inputs, cancellable=True, confirms=confirms)
        self.command = command

    def run(self, action, config, log, cancel):
        code = run_subprocess(self.command, log, cancel)
        return ToolResult(code == 0, f"exit code {code}")


def controller(spec=None, **kwargs):
    """Return a controller of a new session of a spec. Without a spec, the session is the
    model's, shown with its presentation under the title "Model". kwargs are further arguments
    of Controller, e.g., tools."""
    if spec is None:
        spec = model_spec()
        kwargs = {"presentation": ModelPresentation(), "title": "Model", **kwargs}
    return Controller(Session(spec, check_timeout_ms=3_000), **kwargs)


def run(controller, *lines):
    """Do the intents of lines of text and return the last screen. Each intent must be
    accepted or change only the screen, except that of a line that starts with "!", which
    must be refused."""
    for line in lines:
        refused = line.startswith("!")
        screen, outcome = controller.handle(parse(line.lstrip("!")))
        assert outcome.kind in ((REFUSED,) if refused else (ACCEPTED, NONE)), (line, outcome)
    return screen


def card(screen, stage):
    """Return the card of a stage."""
    return next(c for c in screen.cards if c.stage == stage)


def field(screen, name):
    """Return the field of a variable in the open card."""
    return next(f for c in screen.cards for f in c.fields if f.name == name)


def focus(screen):
    """Return the card with the focus, and fail unless exactly one card has it."""
    cards = [c for c in screen.cards if c.focus]
    assert len(cards) == 1, [c.stage for c in cards]
    return cards[0]


def widgets_in(widget):
    """Yield a widget and the widgets inside it."""
    yield widget
    for child in getattr(widget, "children", ()):
        yield from widgets_in(child)


def find(widget, cls):
    """Return the first widget inside a widget, depth first, that has a class, or None."""
    return next((w for w in widgets_in(widget) if cls in classes(w)), None)


def classes(widget):
    """Return the classes of a widget."""
    return set(getattr(widget, "_dom_classes", ()))


def raise_widget_errors(patch=setattr):
    """Let an exception raised by a widget's click handler reach the caller. ipywidgets calls
    the handlers through a CallbackDispatcher, which logs such an exception on the logger
    "traitlets" and goes on, so a test would not see it. patch(object, name, value) replaces
    the dispatcher's __call__, e.g., a pytest monkeypatch's setattr, which undoes it after the
    test; by default, the change lasts, e.g., in a script that replays a walk. ipywidgets is
    imported only here, so that the kernel's tests can import this module."""
    from ipywidgets.widgets.widget import CallbackDispatcher

    def call(dispatcher, *args, **kwargs):
        value = None
        for callback in dispatcher.callbacks:
            result = callback(*args, **kwargs)
            value = result if result is not None else value
        return value

    patch(CallbackDispatcher, "__call__", call)


def changing_state(module):
    """Return the module-level and class-level values of a module that may change: anything
    but constants (str, numbers, None, tuples, frozensets, read-only mappings), functions,
    classes, modules, loggers and regular expressions."""
    constant = (str, int, float, bool, type(None), tuple, frozenset, types.MappingProxyType,
                type, types.FunctionType, types.BuiltinFunctionType, types.ModuleType,
                logging.Logger, re.Pattern, property, classmethod, staticmethod)
    module = importlib.import_module(module)
    changing = []
    for name, value in vars(module).items():
        if name.startswith("__"):
            continue
        if not isinstance(value, constant):
            changing.append(name)
        if isinstance(value, type) and value.__module__ == module.__name__:
            changing += [f"{name}.{attr}" for attr, member in vars(value).items()
                         if not attr.startswith("__") and not isinstance(member, constant)]
    return changing


def trio_spec(stage="Trio"):
    """Return a spec of one stage, by default Trio, with three models a, b and c of one class
    each: a live model or a fake one; x of a needs p of b, and q of b needs n of c."""
    a, b, c = OneOfVar("a", ("x", "y")), OneOfVar("b", ("p", "q")), OneOfVar("c", ("m", "n"))
    return Spec([a, b, c], [Constraint("x needs p", Implies(a == "x", b == "p"), "x needs p."),
                            Constraint("q needs n", Implies(b == "q", c == "n"), "q needs n.")],
                [], [Stage(stage, ["a", "b", "c"])])


class TrioPresentation(Presentation):
    """The trio as buttons, one group per model, in a diagram whose hub is "Hub": the options
    x, p and m are live models, the others fake ones, and a preset "live" picks the live
    ones."""

    CATEGORIES = (Category("live", "Live", "runs.", "both"), Category("fake", "Fake",
                                                                       "reads data.", "in"))
    KINDS = {"x": "live", "p": "live", "m": "live", "y": "fake", "q": "fake", "n": "fake"}

    def field(self, session, name):
        return FieldSpec(kind=BUTTONS, label="model", group=name.upper())

    def categories(self):
        return self.CATEGORIES

    def option_categories(self, session, name):
        return dict(self.KINDS)

    def diagram(self, session, stage):
        nodes = []
        for name in ("a", "b", "c"):
            value = session.configuration.get(name) or ""
            nodes.append(Node(name.upper(), f"Class {name}", value,
                              category=self.KINDS.get(value, "")))
        caption = tuple(Segment(n.value or "?", n.category, not n.value) for n in nodes)
        return Diagram("Hub", tuple(nodes), "", "Name", caption)

    def presets(self, session, stage):
        return (Preset("live", "All live", "", (("a", "x"), ("b", "p"), ("c", "m"))),
                Preset("clash", "A clash", "", (("a", "x"), ("b", "q"))))
