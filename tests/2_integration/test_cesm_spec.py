"""Tests that the CESM spec says what the legacy engine says: the relational constraints, the
stages, and the rows of compsets and grids, with the differences listed here.

The comparisons of rows use every tenth compset, and in the slow tests (--all) every compset.
"""

import ast
import dataclasses
import logging
from pathlib import Path
from types import MappingProxyType

import pytest
import z3

from ProConPy.config_var import cvars
from ProConPy.kernel.engine import Engine
from ProConPy.kernel.spec import Spec, Stage, formula_variables, path_condition, stages
from ProConPy.stage import Guard as LegacyGuard
from ProConPy.stage import Node as LegacyNode
from ProConPy.stage import Stage as LegacyStage
from visualCaseGen.pipeline import TITLES
from visualCaseGen.specs.cesm_spec import cesm_spec
from visualCaseGen.specs.constraints import constraints
from visualCaseGen.specs.variables import NEW
from test_catalog_compile import STANDARD, full_spec, load, require_beta09

# do not show logger output
logger = logging.getLogger()
logger.setLevel(logging.CRITICAL)

#: The rules of the legacy engine that the CESM spec leaves out, since they compare a variable
#: with a value that cesm3_0_beta09 does not have, and are always true on its catalog.
DROPPED = MappingProxyType({
    "GLC, ROF, and WAV cannot be coupled with SLIM.": "COMP_LND has no value slim",
    "wt066v1 wave grid is for MOM6 coupling only": "WAV_GRID has no value wtx0.66v1",
})

#: The messages of the rewritten constraints that differ from those of the legacy rules, by the
#: legacy message: they leave out values that cesm3_0_beta09 does not have.
REWORDED = MappingProxyType({
    "MOSART only has routing input for the r05, r8th, and 0.125nldas2 runoff grids.":
        "MOSART only has routing input for the r05 and 0.125nldas2 runoff grids.",
    # Messages that listed a set of values that the catalog now gives, or that changed
    "A specialized CAM physics package (ADIAB, TJ16, GRAYRAD, HS94, KESSLER) must be selected.":
        "A specialized CAM physics package must be selected.",
    "WACCM-X (WX) requires middle-atmosphere chemistry (CT0MA/CT1MA/CT4MA); "
    "tropospheric/specified chemistry is not allowed.":
        "WACCM-X (WX) requires a waccm_ma chemistry package (e.g., CT0MA); CAM's configure "
        "rejects the other chemistry options.",
})

#: The rewritten constraints that are stricter than the legacy rules, with why.
STRICTER = MappingProxyType({
    "WACCM-X (WX) requires middle-atmosphere chemistry (CT0MA/CT1MA/CT4MA); "
    "tropospheric/specified chemistry is not allowed.":
        "cam/bld/configure stops when -waccmx comes with a -chem package that does not contain "
        "waccm_ma, which CT1MA (waccm_tsmlt_mam5) and CT4MA (waccm_t4ma_mam5) do not",
})

#: The rewritten constraints that say what the legacy rules say only where a condition holds,
#: with the condition (over the CESM spec's variables) and why.
_RUNOFF = "the legacy rule is on CUSTOM_ROF_GRID, which has a value only with a custom grid"
CONDITIONAL = MappingProxyType({
    "JRA025 and rx1 runoff grids can only be selected if DROF is the runoff component.":
        (lambda v: v["GRID_MODE"] == "Custom", _RUNOFF),
    "r05mz runoff grid can only be selected if MIZUROUTE is the runoff component.":
        (lambda v: v["GRID_MODE"] == "Custom", _RUNOFF),
    "When Core2 forcing is selected for the ocean component, the runoff grid must be set to "
    "rx1.": (lambda v: v["GRID_MODE"] == "Custom", _RUNOFF),
    "When JRA forcing is selected for the ocean component, the runoff grid must be set to "
    "JRA025.": (lambda v: v["GRID_MODE"] == "Custom", _RUNOFF),
    "When GLOFAS forcing is selected for the ocean component, the runoff grid must be set to "
    "GLOFAS.": (lambda v: v["GRID_MODE"] == "Custom", _RUNOFF),
    "Not a valid MOM6 grid.":
        (lambda v: v["OCN_GRID"] != NEW, "a new ocean grid, \"(new)\", is a MOM6 grid"),
})

#: The legacy variables that are status variables, i.e., confirmations in the CESM spec.
STATUS = ("MOM6_BATHY_STATUS", "MESH_MASK_MOD_STATUS", "FSURDAT_MOD_STATUS",
          "ROF_OCN_MAPPING_STATUS", "WW3_INPUT_STATUS", "CASE_CREATOR_STATUS")

#: The legacy variables that are the grid variables of the CESM spec.
RENAMED = MappingProxyType({f"CUSTOM_{c}_GRID": f"{c}_GRID"
                            for c in ("ATM", "LND", "OCN", "ROF", "WAV")})

#: The variables that are Booleans in the CESM spec, and strings "True" or "False" in the
#: legacy engine.
BOOLEANS = ("OCN_CYCLIC_X", "FSURDAT_IDEALIZED", "LND_INCLUDE_NONVEG")

#: The stages of the CESM pipeline that no legacy stage asks, with why.
ADDED = MappingProxyType({
    "GlacierGrid": "the legacy custom grid takes the glacier grid of CIME's default-grid rules",
})

#: The stages of the CESM pipeline by the titles of the legacy stages, where a question asked in
#: two legacy stages, one per alternative, is asked in one.
LEGACY_TITLES = MappingProxyType({
    **{title: stage for stage, title in TITLES.items()},
    "Supported compsets": "StandardCompset",
    "Base Land Grid": "LandGrid",
    "fsurdat ": "Fsurdat",
})


@pytest.fixture(scope="module")
def cesm():
    """Return the legacy engine's rules, the catalog, the CESM spec and its domain clauses."""
    loaded = load()
    loaded.spec = cesm_spec(loaded.catalog)
    loaded.domains = {a.name: a.formula for a in loaded.spec.assertions() if a.kind == "domain"}
    return loaded


@pytest.fixture(params=["sample", pytest.param("all", marks=pytest.mark.slow)])
def every(request):
    """Return a function that keeps every tenth item, or in the slow tests every item."""
    if request.param == "all":
        return list
    return lambda items: list(items)[::10]


def holds(formula, assumptions):
    """Return True if z3 proves a formula from assumptions."""
    solver = z3.Solver()
    solver.set("timeout", 60_000)
    solver.add(*assumptions)
    solver.add(z3.Not(formula))
    answer = solver.check()
    assert answer != z3.unknown, formula
    return answer == z3.unsat


def domains(cesm, formulas):
    """Return the domain clauses of the CESM spec's variables that formulas use."""
    names = set().union(*(formula_variables(f) for f in formulas))
    return [formula for name, formula in cesm.domains.items() if name in names]


def test_constraints_are_the_legacy_rules(cesm):
    """Each rewritten constraint is equivalent to the legacy rule with the same message, or the
    message of REWORDED, on the values of the CESM spec's variables. The differences are those
    of DROPPED, CONDITIONAL and STRICTER."""
    spec, v = cesm.spec, {x.name: x for x in cesm.spec.variables}
    legacy = {c.message: c.formula for c in cesm.relational}
    names = {c.name for c in constraints(v, cesm.catalog)}
    rewritten = {c.message: c for c in spec.constraints if c.name in names}
    assert list(rewritten) == [REWORDED.get(m, m) for m in legacy if m not in DROPPED]
    counts = dict(equivalent=0, conditional=0, stricter=0, dropped=0)
    for message, formula in legacy.items():
        # The legacy runoff grid of a custom grid is the runoff grid of the CESM spec, and a
        # legacy "True" or "False" is a Boolean of the CESM spec
        pairs = [(z3.String("CUSTOM_ROF_GRID"), v["ROF_GRID"])]
        pairs += [(z3.String(n), z3.If(v[n], z3.StringVal("True"), z3.StringVal("False")))
                  for n in BOOLEANS]
        formula = spec.normalize(z3.substitute(formula, *pairs))
        if message in DROPPED:
            assert holds(formula, domains(cesm, [formula])), message
            counts["dropped"] += 1
            continue
        constraint = rewritten[REWORDED.get(message, message)]
        new = spec.normalize(constraint.formula)
        same, assumed = new == formula, domains(cesm, [new, formula])
        if message in CONDITIONAL:
            condition = CONDITIONAL[message][0](v)
            assert not holds(same, assumed), message
            assert holds(same, assumed + [condition]), message
            counts["conditional"] += 1
        elif message in STRICTER:
            assert holds(z3.Implies(new, formula), assumed), message
            assert not holds(z3.Implies(formula, new), assumed), message
            counts["stricter"] += 1
        else:
            assert holds(same, assumed), message
            counts["equivalent"] += 1
    print(f"\n{len(legacy)} legacy rules: {counts}")
    assert counts == dict(
        equivalent=len(legacy) - len(DROPPED) - len(CONDITIONAL) - len(STRICTER),
        conditional=len(CONDITIONAL), stricter=len(STRICTER), dropped=len(DROPPED))


def legacy_stages():
    """Yield each legacy stage with the conditions under which it is asked: the conditions of
    the guards above it, and the relevance conditions of the stages above it and its own."""
    def visit(node, conditions):
        if isinstance(node, LegacyGuard):
            conditions = conditions + [node._branch_condition]
        elif node._relevance_condition is not None:
            conditions = conditions + [node._relevance_condition]
        if isinstance(node, LegacyStage):
            yield node, conditions
        for child in node._children:
            yield from visit(child, conditions)

    for node in LegacyNode.top_level():
        yield from visit(node, [])


def test_pipeline_asks_what_the_legacy_stages_ask(cesm):
    """Each stage of the CESM pipeline asks the variables of its legacy stages, under the same
    conditions, with a confirmation where a legacy stage has a status variable, and with the
    same fixed defaults. The differences: a status variable is a confirmation, CUSTOM_<c>_GRID
    is <c>_GRID, a question asked in two legacy stages, one per alternative, is asked once,
    under the disjunction of their conditions, and the stages of ADDED, with their defaults,
    are new."""
    spec = cesm.spec
    order = stages(spec.pipeline)
    by_stage = {stage.name: [] for stage in order}
    for legacy, conditions in legacy_stages():
        by_stage[LEGACY_TITLES[legacy._title]].append((legacy, conditions))
    assert sum(map(len, by_stage.values())) == len(order) - len(ADDED) + 3
    for stage in order:
        if stage.name in ADDED:
            assert by_stage[stage.name] == [], stage.name
            continue
        asked = []
        for legacy, conditions in by_stage[stage.name]:
            names = [RENAMED.get(x.name, x.name) for x in legacy._varlist]
            assert [n for n in names if n not in STATUS] == list(stage.variables), stage.name
            confirmed = any(n in STATUS for n in names)
            assert confirmed == ("require-confirm" in stage.policy), stage.name
            asked.append(z3.And(conditions) if conditions else z3.BoolVal(True))
        legacy_path = z3.Or(asked) if len(asked) > 1 else asked[0]
        path = path_condition(spec.pipeline, stage.name)
        same = path == legacy_path
        assert holds(same, domains(cesm, [path, legacy_path])), stage.name
    # The fixed defaults, i.e., those that are values, not computed from other values
    legacy_defaults = {RENAMED.get(n, n): x._default_value for n, x in cvars.items()
                       if x._default_value is not None and not callable(x._default_value)}
    added = {n for s in order if s.name in ADDED for n in s.variables}
    defaults = {x.name: x.default for x in spec.variables
                if x.default is not None and x.name not in added}
    assert {n: d for n, d in legacy_defaults.items() if n != "NINST"} == defaults


def test_rows_are_those_of_the_legacy_rules(cesm, every):
    """The compsets and resolutions that a session can choose are those that the tables allow
    together with the legacy rules: the dropped rules and literals change no row."""
    engine, legacy = Engine(cesm.spec), Engine(full_spec(cesm))
    row = engine.validities(STANDARD, ["COMPSET_ALIAS"])
    assert row == legacy.validities(STANDARD, ["COMPSET_ALIAS"])
    checked = 0
    for compset in every(cesm.catalog.compsets):
        if not row["COMPSET_ALIAS"][compset.alias]:
            continue
        sigma = {**STANDARD, "COMPSET_ALIAS": compset.alias, "GRID_MODE": "Standard"}
        assert engine.validities(sigma, ["GRID"]) == legacy.validities(sigma, ["GRID"]), \
            compset.alias
        checked += 1
    print(f"\nGRID rows of {checked} compsets checked")


def test_custom_grids_need_mom6_or_clm(cesm):
    """The compsets whose custom grid the tables resolve unlike the case creator cannot have a
    custom grid, with the rewritten constraints as with the legacy ones."""
    require_beta09(cesm)
    engine = Engine(cesm.spec)
    for alias in ("A1850DLND", "ADWAV", "T1850Gg", "T1850Ga", "T1850Gag"):
        assert engine.valid({**STANDARD, "COMPSET_ALIAS": alias}, "GRID_MODE", "Custom") is False


#: The literal lists of values that the constraints may contain: facts about a few named values,
#: each checked against the catalog. Any other list of values is a set that the catalog gives.
LITERAL_LISTS = frozenset(frozenset(values) for values in (
    ("0.125nldas2", "CLM_USRDAT"), ("CLM45", "CLM50"),
    ("CRUJRA2024", "CRUJRA2024b"), ("IAF", "NYF"), ("JRA025", "rx1"), ("NYF", "IAF"),
    ("SCPL", "GCPL"), ("SDYN", "NUDG"), ("cism", "dglc"), ("clm", "dlnd"), ("drof", "srof"),
    ("0.9x1.25", "1.9x2.5", "4x5"), ("1x1_smallvilleIA", "1x1_cidadinhoBR", "1x1_numaIA"),
    ("NULL", "GLOFAS", "CPLHIST"), ("r05", "0.125nldas2", "null"), ("r05", "r01", "null"),
    ("1x1_mexicocityMEX", "1x1_vancouverCAN", "1x1_urbanc_alpha", "CLM_USRDAT"),
    ("LT", "MT", "WA", "WX"), ("rx1", "JRA025", "JRA025v2", "GLOFAS"),
    ("tx2_3v2", "tx2_3v3", "tx2_0v1", "tx0.25v1"),
    ("CSO", "CT1S1", "CT1S2", "CT4S2", "CT1MA", "CT4MA"),
    ("QIA", "WISOQIA", "CRUJRA2024", "CRUJRA2024b", "CRUv7", "GSWP3v1", "NLDAS2", "1PT"),
))


def test_sets_of_values_come_from_the_catalog():
    """The constraints module contains no list or tuple of two or more strings but those of
    LITERAL_LISTS: any other is a set of values that the catalog should give."""
    path = Path(__file__).parents[2] / "visualCaseGen/specs/constraints.py"
    lists = {frozenset(e.value for e in node.elts) for node in ast.walk(ast.parse(path.read_text()))
             if isinstance(node, (ast.Tuple, ast.List)) and len(node.elts) >= 2
             and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts)}
    assert lists <= LITERAL_LISTS, sorted(map(sorted, lists - LITERAL_LISTS))


def test_rules_name_only_values_of_the_catalog(cesm, caplog):
    """On the catalog's CESM version, every value that a rule names is a value of its variable,
    so no comparison is decided."""
    variables = {x.name: x for x in cesm.spec.variables}
    with caplog.at_level(logging.WARNING, logger="visualCaseGen.specs.constraints"):
        constraints(variables, cesm.catalog)
    assert caplog.records == []


def test_values_a_cesm_version_lacks_decide_their_comparisons(cesm, caplog):
    """A CESM version without a value that a rule names, or without a value of a set that the
    catalog gives, still gets a spec: the comparisons with the value are decided, and a warning
    names it."""
    variables = {x.name: x for x in cesm.spec.variables}
    lacking = {"COMP_ATM_OPTION": "NLDAS2", "ATM_GRID": "ne30np4", "COMP_ROF": "mizuroute"}
    for name, value in lacking.items():
        x = variables[name]
        variables[name] = dataclasses.replace(x, values=[o for o in x.values if o != value])
    with caplog.at_level(logging.WARNING, logger="visualCaseGen.specs.constraints"):
        result = constraints(variables, cesm.catalog)
    warned = " ".join(r.getMessage() for r in caplog.records)
    for name, value in lacking.items():
        assert f"{name} = {value!r}" in warned
    # The spec accepts the constraints: every literal they compare with is a value
    Spec(list(variables.values()), result, [], [Stage("All", [])])
