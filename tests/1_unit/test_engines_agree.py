"""A script that sets values stage by stage and reads the valid options before each value, as
CrocoDash drives a configurator, gives the same results on the legacy engine and on the kernel.

The spec is written once for the kernel. A small helper builds the same variables, constraints
and stages on the legacy engine, for specs without SomeOfVars, tables or Choices."""

import z3
from z3 import Implies

from ProConPy.config_var import ConfigVar, cvars
from ProConPy.config_var_int import ConfigVarInt
from ProConPy.config_var_str import ConfigVarStr
from ProConPy.csp_solver import csp
from ProConPy.kernel.session import Session
from ProConPy.kernel.spec import (Constraint, NumericVar, OneOfVar, Spec, Stage, When,
                                  path_condition, stages)
from ProConPy.stage import Stage as LegacyStage


class _FakeStageWidget:
    """Minimal stand-in for StageWidget exercising only what Stage calls on its widget."""

    def __init__(self):
        self.stage = None

    def add_child_stages(self, first_child=None):
        pass

    def remove_child_stages(self):
        pass


def model_spec():
    """A mode, a level asked only in detailed mode, physics, and tiles that need cores."""
    mode = OneOfVar("mode", ("simple", "detailed"))
    level = OneOfVar("level", ("low", "high"))
    physics = OneOfVar("physics", ("simple", "complex"))
    tiles, cores = OneOfVar("tiles", (1, 2, 4)), NumericVar("cores", "int", 1, 8)
    constraints = [
        Constraint("simple is low", Implies(mode == "simple", level == "low"), "low"),
        Constraint("high is complex", Implies(level == "high", physics == "complex"), "complex"),
        Constraint("complex is tiled", Implies(physics == "complex", tiles >= 2), "tiled"),
        Constraint("a core per tile", tiles <= cores, "cores"),
    ]
    pipeline = [Stage("Mode", ["mode"]), When(mode == "detailed", [Stage("Level", ["level"])]),
                Stage("Physics", ["physics"]), Stage("Resources", ["tiles", "cores"])]
    return Spec([mode, level, physics, tiles, cores], constraints, [], pipeline)


def legacy_configurator(spec):
    """Build a spec on the legacy engine: a ConfigVar per variable, with the values of a
    OneOfVar as its options; the constraints and bounds as relational constraints (the kernel's
    variables are z3 constants of the same names); the stages as a chain of child stages, each
    with its path condition as its relevance condition. Defaults and single valid options are
    not set by the legacy stages, as the kernel does not set them without a policy."""
    ConfigVar.reboot()
    LegacyStage.reboot()
    for variable in spec.variables:
        if isinstance(variable, OneOfVar) and variable.type == "str":
            ConfigVarStr(variable.name)
        elif variable.type == "int":
            ConfigVarInt(variable.name)
        else:
            raise NotImplementedError(f"{variable._describe()} is not supported by the helper.")
    parent = None
    for stage in stages(spec.pipeline):
        condition = path_condition(spec.pipeline, stage.name)
        parent = LegacyStage(stage.name, stage.name, widget=_FakeStageWidget(),
                             varlist=[cvars[n] for n in stage.variables], parent=parent,
                             auto_set_default_value=False, auto_set_valid_option=False,
                             relevance_condition=None if z3.is_true(condition) else condition)
    csp.initialize(cvars, {a.formula: a.name for a in spec.assertions()
                           if a.kind in ("constraint", "bounds")}, LegacyStage.first())
    for variable in spec.variables:
        if isinstance(variable, OneOfVar):
            cvars[variable.name].options = list(variable.values)


def run_script(active, valid_options, assign, choices):
    """Set the values stage by stage. Return the valid options of each variable before it is
    set."""
    seen = []
    for stage, values in choices:
        assert active() == stage
        for name, value in values.items():
            seen.append((name, valid_options(name)))
            assign(name, value)
    assert active() is None
    return seen


#: Two runs of the script: the detailed mode asks the level, the simple mode skips it.
RUNS = [
    [("Mode", {"mode": "detailed"}), ("Level", {"level": "high"}),
     ("Physics", {"physics": "complex"}), ("Resources", {"cores": 4, "tiles": 4})],
    [("Mode", {"mode": "simple"}), ("Physics", {"physics": "simple"}),
     ("Resources", {"cores": 2, "tiles": 1})],
]


def test_script_gives_the_same_results_on_both_engines():
    results = []
    for choices in RUNS:
        session = Session(model_spec(), check_timeout_ms=3_000)
        views = session.views
        kernel = run_script(lambda: session.active, lambda n: views[n].valid_options,
                            lambda n, v: setattr(views[n], "value", v), choices)
        legacy_configurator(model_spec())
        legacy = run_script(lambda: LegacyStage.active() and LegacyStage.active().title,
                            lambda n: cvars[n].valid_options,
                            lambda n, v: setattr(cvars[n], "value", v), choices)
        assert kernel == legacy
        results.append((kernel, views["level"].value, cvars["level"].value))
    assert results == [
        ([("mode", ["simple", "detailed"]), ("level", ["low", "high"]), ("physics", ["complex"]),
          ("cores", []), ("tiles", [2, 4])], "high", "high"),
        # The skipped stage's variable gets the same value on both engines
        ([("mode", ["simple", "detailed"]), ("physics", ["simple", "complex"]),
          ("cores", []), ("tiles", [1, 2])], "low", "low"),
    ]
