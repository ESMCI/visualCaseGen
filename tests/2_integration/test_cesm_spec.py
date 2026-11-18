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
from ProConPy.kernel.spec import (Choice, Has, SomeOfVar, Spec, Stage, When, formula_variables,
                                  path_condition, stages)
from ProConPy.stage import Guard as LegacyGuard
from ProConPy.stage import Node as LegacyNode
from ProConPy.stage import Stage as LegacyStage
from visualCaseGen.pipeline import HEADINGS, TITLES
from visualCaseGen.specs.cesm_spec import cesm_spec
from visualCaseGen.specs.constraints import constraints
from visualCaseGen.specs.variables import NEW, NONE
from test_catalog_compile import STANDARD, full_spec, load, require_beta09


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

#: The message of the rule that CISM names each ice sheet once.
CISM_ONCE = ("CISM names each ice sheet once, as AIS-EVOLVE or AIS-NOEVOLVE, and GRIS-EVOLVE or "
             "GRIS-NOEVOLVE; EVOLVE and NOEVOLVE stand for Greenland alone and take no other "
             "option.")

#: The constraints that no legacy rule has, with why.
ADDED_RULES = MappingProxyType({
    CISM_ONCE:
        "the ConfigVar engine checks each option on its own, so it never sees a combination "
        "of options; the catalog names each ice sheet once, e.g., in T1850Gag",
})

#: The rule on the simple CAM options, which the tables and the rule on the specialized physics
#: imply.
SIMPLE_CAM = "Simple CAM physics options can only be picked if all other components are stub."

#: The rules on the glacier grid, which depend on the ice sheets that CISM's options name.
GLACIER_GRID_RULES = (
    "An Antarctic-only (AIS) CISM configuration requires the ais8 GLC grid.",
    "A Greenland-only (GRIS, or EVOLVE/NOEVOLVE) CISM configuration requires a gris4 or gris20 "
    "GLC grid.",
    "Running both ice sheets (AIS and GRIS) requires the two-sheet ais8:gris4 GLC grid.",
)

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
    of DROPPED, CONDITIONAL and STRICTER and those of the rules about one option. The rules of
    ADDED_RULES are new.

    A rule about one option, e.g., that CICE's PRES needs DOCN, tests whether the options
    include it (Has), so it holds whatever other options come with it, since CIME reads an
    option anywhere in a compset's name. The legacy rule compares the text of the options, so
    it holds only for exactly the options of its literal, e.g., PRES but not PRES%CMIP6. The
    two rules therefore agree when each set of options that they read holds one option, and
    differ for some choice of two options in each set. These rules count as conditional, and
    a condition of CONDITIONAL, if any, is needed with one option too. The rule of STRICTER
    also tests options, and is stricter for any options.
    """
    spec, v = cesm.spec, {x.name: x for x in cesm.spec.variables}
    legacy = {c.message: c.formula for c in cesm.relational}
    names = {c.name for c in constraints(v, cesm.catalog)}
    rewritten = {c.message: c for c in spec.constraints
                 if c.name in names and c.message not in ADDED_RULES}
    assert list(rewritten) == [REWORDED.get(m, m) for m in legacy if m not in DROPPED]
    assert set(ADDED_RULES) <= names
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
        conditions = [CONDITIONAL[message][0](v)] if message in CONDITIONAL else []
        if message in STRICTER:
            assert holds(z3.Implies(new, formula), assumed), message
            assert not holds(z3.Implies(formula, new), assumed), message
            counts["stricter"] += 1
        elif uses_has(constraint.formula):
            assert agrees(cesm, 1, new, formula, conditions), message
            assert not agrees(cesm, 2, new, formula, conditions), message
            # The conditions are needed even with one option
            assert not (conditions and agrees(cesm, 1, new, formula, [])), message
            counts["conditional"] += 1
        elif conditions:
            assert not holds(same, assumed), message
            assert holds(same, assumed + conditions), message
            counts["conditional"] += 1
        else:
            assert holds(same, assumed), message
            counts["equivalent"] += 1
    print(f"\n{len(legacy)} legacy rules: {counts}")
    # The counts depend on the catalog through known(), so they are pinned for beta09 only
    if cesm.catalog.tag.startswith("cesm3_0_beta09"):
        assert counts == dict(equivalent=50, conditional=34, stricter=1, dropped=2)


def uses_has(formula):
    """Return True if a formula tests a set of options with Has, i.e., it contains a constant
    whose z3 sort is a set.

    z3.z3util.get_vars is not used, since it keeps one constant per name: the text of a
    multi-select variable, a z3 string with the name of its set, could hide the set.
    """
    terms, seen = [formula], set()
    while terms:
        term = terms.pop()
        if term.get_id() not in seen:
            seen.add(term.get_id())
            if z3.is_const(term) and z3.is_array(term):
                return True
            terms.extend(term.children())
    return False


def agrees(cesm, count, new, legacy, conditions):
    """Return True if z3 proves that the normalized formulas of a rewritten rule and its
    legacy rule agree when each set of options that they read holds count options and the
    conditions hold."""
    pair, chosen = options_of(cesm.spec, count, new, legacy)
    return holds(pair[0] == pair[1], domains(cesm, pair) + chosen + conditions)


def options_of(spec, count, *formulas):
    """Return the formulas in which each multi-select variable holds count options, and the
    formulas that choose those options.

    Each test Has(X, value) becomes X_1 == value or ... or X_count == value, for strings X_i
    that take different values of X. After normalizing, a formula tests a multi-select
    variable only with Has. The formulas no longer contain the multi-select variables, so
    their domain clauses, which z3 handles slowly, are not needed. Two or more options leave
    out "(none)", which comes with no other option.
    """
    names = set().union(*(formula_variables(f) for f in formulas))
    sets = [x for x in spec.variables if isinstance(x, SomeOfVar) and x.name in names]
    pairs, chosen = [], []
    for x in sets:
        ones = [z3.String(f"{x.name}_{i}") for i in range(1, count + 1)]
        pairs += [(Has(x, value), z3.Or([one == z3.StringVal(value) for one in ones]))
                  for value in x.values]
        values = [value for value in x.values if count == 1 or value != NONE]
        chosen += [z3.Or([one == z3.StringVal(value) for value in values]) for one in ones]
        if count > 1:
            chosen.append(z3.Distinct(*ones))
    result = [z3.substitute(f, *pairs) if pairs else f for f in formulas]
    for formula in result:
        assert not {x.name for x in sets} & formula_variables(formula), formula
    return result, chosen


#: For the rewritten rules about an option, cases that the spec decides: an assignment, a
#: variable, a value, and whether the value is valid. A value that is not valid names the
#: rule, by the start of its message, among the reasons.
#:
#: For a model that takes any number of options, e.g., CAM or CICE, a case gives two options,
#: and the rule decides it unlike its legacy rule, which reads exactly the options of its
#: literal. A model that takes exactly one option by CIME's modifier_mode, e.g., DATM or CLM,
#: cannot take two (Catalog.modifier_modes), so its cases give one option, which the rule
#: decides as its legacy rule does; these cases keep each rule tested.
#:
#: Four rules have no case:
#:  - the rule on the simple CAM options. The tables refuse a simple option with an option of
#:    another physics, e.g., {HS94, CT1S1}, before any rule. With the rule on the specialized
#:    physics, the tables imply this rule, so no case can show a difference.
#:  - the three rules of GLACIER_GRID_RULES. With the rule that CISM names each ice sheet once,
#:    they decide every set of options as the legacy rules do
#:    (test_cism_options_name_each_ice_sheet_once).
OPTION_CASES = (
    ("When in aquaplanet mode", {"COMP_OCN": "docn", "COMP_OCN_OPTION": {"AQP1"}},
     "OCN_GRID", "tx2_3v2", False),
    ("SCAM (single-column CAM)", {"COMP_ATM": "cam", "COMP_ATM_OPTION": {"SCAM", "CT2S1"}},
     "ATM_GRID", "0.9x1.25", False),
    ("JRA forcing", {"COMP_ATM": "datm", "COMP_ATM_OPTION": {"JRA"}},
     "ATM_GRID", "T62", False),
    ("Core2 forcing can only", {"COMP_ATM": "datm", "COMP_ATM_OPTION": {"IAF"}},
     "ATM_GRID", "TL319", False),
    ("PORT", {"COMP_ATM": "cam", "COMP_ATM_OPTION": {"PORT", "CT1S1"}}, "COMP_OCN", "mom",
     False),
    ("CAM7 LT/MT/WA/WX", {"COMP_ATM": "cam", "COMP_ATM_PHYS": "CAM70",
                          "COMP_ATM_OPTION": {"MT", "CT4S2", "PORT"}},
     "ATM_GRID", "0.9x1.25", False),
    ("WACCM-X", {"COMP_ATM": "cam", "COMP_ATM_PHYS": "CAM70"},
     "COMP_ATM_OPTION", {"WX", "CSO", "PORT"}, False),
    ("Specified dynamics", {"COMP_ATM": "cam", "COMP_ATM_OPTION": {"CT2S1", "NUDG"}},
     "INITTIME", "2000", False),
    ("SCAM runs", {"COMP_ATM": "cam", "COMP_ATM_OPTION": {"SCAM", "CT2S1"}},
     "COMP_ROF", "mosart", False),
    ("Aquaplanet data ocean", {"COMP_OCN": "docn", "COMP_OCN_OPTION": {"AQP1"}},
     "COMP_LND", "clm", False),
    ("Prescribed CICE", {"COMP_ICE": "cice", "COMP_ICE_OPTION": {"PRES", "CMIP6"}},
     "COMP_OCN", "mom", False),
    ("With CAM and a prescribed-SST", {"COMP_ATM": "cam", "COMP_OCN": "docn",
                                       "COMP_OCN_OPTION": {"DOM"}, "COMP_ICE": "cice"},
     "COMP_ICE_OPTION", {"PRES", "CMIP6"}, True),
    ("The slab ocean model", {"COMP_OCN": "docn", "COMP_OCN_OPTION": {"SOM"},
                              "COMP_ICE": "cice"},
     "COMP_ICE_OPTION", {"PRES", "CMIP6"}, False),
    ("DOCN%IAF", {"COMP_OCN": "docn"}, "COMP_OCN_OPTION", {"IAF"}, False),
    ("DATM%MOSARTTEST", {"COMP_ATM": "datm"}, "COMP_ATM_OPTION", {"MOSARTTEST"}, False),
    ("CLM can only be forced", {"COMP_ATM": "datm", "COMP_LND": "clm", "COMP_OCN": "socn",
                                "COMP_ICE": "sice"},
     "COMP_ATM_OPTION", {"GSWP3v1"}, True),
    ("CLM4.5 has no tuning mode", {"COMP_ATM": "datm", "COMP_LND": "clm",
                                   "COMP_LND_PHYS": "CLM45"},
     "COMP_ATM_OPTION", {"CRUJRA2024"}, False),
    ("Land-only DATM forcings", {"COMP_ATM": "datm", "COMP_ATM_OPTION": {"GSWP3v1"}},
     "COMP_OCN", "docn", False),
    ("Data atmosphere and data runoff", {"COMP_ATM": "datm", "COMP_ROF": "drof",
                                         "COMP_ATM_OPTION": {"NYF"}},
     "COMP_ROF_OPTION", {"JRA"}, False),
    ("Data atmosphere and data runoff", {"COMP_ATM": "datm", "COMP_ROF": "drof",
                                         "COMP_ATM_OPTION": {"NYF"}},
     "COMP_ROF_OPTION", {"NYF"}, True),
    ("A data land model", {"COMP_LND": "dlnd", "COMP_GLC": "cism"},
     "COMP_LND_OPTION", {"SCPL"}, True),
    ("FATES with CLM4.5/CLM5", {"COMP_LND": "clm", "COMP_LND_PHYS": "CLM50",
                                "COMP_LND_OPTION": {"FATES"}},
     "INITTIME", "HIST", False),
    ("NOANTHRO", {"COMP_LND": "clm", "COMP_LND_OPTION": {"SP-NOANTHRO"}},
     "INITTIME", "2000", False),
    ("NLDAS2 forcing", {"COMP_ATM": "datm", "COMP_ATM_OPTION": {"NLDAS2"}},
     "INITTIME", "1850", False),
    ("1PT tower forcing", {"COMP_ATM": "datm", "COMP_ATM_OPTION": {"1PT"}},
     "ATM_GRID", "0.9x1.25", False),
    ("The 1x1_smallvilleIA", {"COMP_LND": "clm", "ATM_GRID": "1x1_smallvilleIA"},
     "COMP_LND_OPTION", {"BGC-CROP"}, True),
    ("When Core2 forcing", {"GRID_MODE": "Custom", "COMP_ROF": "drof",
                            "COMP_ROF_OPTION": {"NYF"}},
     "ROF_GRID", "r05", False),
    ("When JRA forcing", {"GRID_MODE": "Custom", "COMP_ROF": "drof",
                          "COMP_ROF_OPTION": {"JRA"}},
     "ROF_GRID", "r05", False),
    ("When GLOFAS forcing", {"GRID_MODE": "Custom", "COMP_ROF": "drof",
                             "COMP_ROF_OPTION": {"GLOFAS"}},
     "ROF_GRID", "r05", False),
)


def test_a_rule_about_an_option_holds_whatever_options_come_with_it(cesm):
    """Each case of OPTION_CASES is decided as it says: a rule about an option applies when
    the options include it, e.g., PRES%CMIP6 needs DOCN as PRES does. Every rewritten rule
    that tests options has a case, except the four that OPTION_CASES names."""
    # The cases name options of the cesm3_0_beta09 catalog, e.g., CT2S1 and CRUJRA2024
    require_beta09(cesm)
    engine = Engine(cesm.spec)
    variables = {x.name: x for x in cesm.spec.variables}
    rules = {c.message: c.formula for c in constraints(variables, cesm.catalog)}
    for start, sigma, name, value, valid in OPTION_CASES:
        assert any(m.startswith(start) for m in rules), start
        sigma = {n: frozenset(x) if isinstance(x, set) else x for n, x in sigma.items()}
        value = frozenset(value) if isinstance(value, set) else value
        assert engine.valid(sigma, name, value) is valid, start
        if not valid:
            reasons = engine.explain(sigma, name, value).assertions
            assert any(n.startswith(start) for _, n in reasons), start
    without = {m for m, formula in rules.items() if uses_has(formula)
               and m not in ADDED_RULES and not any(m.startswith(c[0]) for c in OPTION_CASES)}
    assert without == {SIMPLE_CAM, *GLACIER_GRID_RULES}


@pytest.mark.parametrize("sigma, name, value, valid", [
    ({"COMP_ATM": "datm"}, "COMP_ATM_OPTION", {"GSWP3v1", "CRUv7"}, False),
    ({"COMP_LND": "clm"}, "COMP_LND_OPTION", {"SP", "BGC"}, False),
    ({"COMP_LND": "dlnd"}, "COMP_LND_OPTION", {"SCPL", "RCPL"}, False),
    ({"COMP_OCN": "docn"}, "COMP_OCN_OPTION", {"DOM", "SOM"}, False),
    ({"COMP_ICE": "cice"}, "COMP_ICE_OPTION", {"PRES", "CMIP6"}, True),
    ({"COMP_ATM": "cam", "COMP_ATM_PHYS": "CAM70"}, "COMP_ATM_OPTION", {"LT", "CT1S1"}, True),
], ids=["datm", "clm", "dlnd", "docn", "cice", "cam"])
def test_a_model_takes_as_many_options_as_cime_allows(cesm, sigma, name, value, valid):
    """A model takes as many options as its modifier_mode in CIME allows, since
    create_newcase refuses any other number: DATM, CLM, DLND and DOCN take exactly one, while
    CICE and CAM take any number. A refusal names the model's rule."""
    engine = Engine(cesm.spec)
    sigma = {n: frozenset(x) if isinstance(x, set) else x for n, x in sigma.items()}
    assert engine.valid(sigma, name, frozenset(value)) is valid
    if not valid:
        model = next(m for n, m in sigma.items() if not n.endswith("_PHYS"))
        reasons = engine.explain(sigma, name, frozenset(value)).assertions
        assert ("constraint", f"{name[5:8]} {model} option count") in reasons


def test_cism_options_name_each_ice_sheet_once(cesm):
    """CISM's options name each ice sheet at most once, and EVOLVE or NOEVOLVE stands alone;
    an Antarctic and a Greenland option together, as in CESM's two-sheet compsets, are valid.
    The compsets' row is that of the legacy rules (test_rows_are_those_of_the_legacy_rules),
    so the rule excludes no compset of the catalog. With this rule and the table constraint
    "GLC options or (none)", the rules of GLACIER_GRID_RULES are equivalent to the legacy
    rules."""
    # The test names CISM's options of the cesm3_0_beta09 catalog
    require_beta09(cesm)
    spec = cesm.spec
    formulas = {c.name: c.formula for c in spec.constraints}
    given = [spec.normalize(formulas[n]) for n in (CISM_ONCE, "GLC options or (none)")]
    legacy = {c.message: c.formula for c in cesm.relational}
    for message in GLACIER_GRID_RULES:
        new, old = spec.normalize(formulas[message]), spec.normalize(legacy[message])
        assert holds(new == old, domains(cesm, [new, old, *given]) + given), message
    engine = Engine(spec)
    sigma = {"COMP_GLC": "cism"}
    for options, valid in ((("AIS-EVOLVE", "AIS-NOEVOLVE"), False),
                           (("GRIS-EVOLVE", "GRIS-NOEVOLVE"), False),
                           (("EVOLVE", "NOEVOLVE"), False), (("EVOLVE", "GRIS-EVOLVE"), False),
                           (("NOEVOLVE", "AIS-NOEVOLVE"), False),
                           (("AIS-EVOLVE", "GRIS-NOEVOLVE", "EVOLVE"), False),
                           (("AIS-EVOLVE", "GRIS-EVOLVE"), True),
                           (("AIS-EVOLVE", "GRIS-NOEVOLVE"), True), (("EVOLVE",), True)):
        assert engine.valid(sigma, "COMP_GLC_OPTION", frozenset(options)) is valid, options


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
    # A rule tests whether the options include NLDAS2, and compares the other two
    assert "COMP_ATM_OPTION has 'NLDAS2'" in warned
    assert "ATM_GRID = 'ne30np4'" in warned and "COMP_ROF = 'mizuroute'" in warned
    # The spec accepts the constraints: every literal they compare with is a value
    Spec(list(variables.values()), result, [], [Stage("All", [])])


def test_each_branch_of_a_choice_has_a_heading(cesm):
    """pipeline.HEADINGS names the first stage of each branch of a Choice, and no other stage,
    so that the frontends show every branch under its heading. A renamed first stage would
    otherwise lose its heading without a failure."""
    firsts = []

    def walk(nodes):
        for node in nodes:
            if isinstance(node, Choice):
                for when in node.whens:
                    firsts.append(stages(when.pipeline)[0].name)
                    walk(when.pipeline)
            elif isinstance(node, When):
                walk(node.pipeline)

    walk(cesm.spec.pipeline)
    assert set(HEADINGS) == set(firsts)
