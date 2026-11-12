"""Tests for a session of the CESM spec, on the catalogs of CESMROOT: the pipeline, the stages
that wait for a confirmation, random interactions that reach Launch, and the names that
visualCaseGen derives from a session.

The session of the module runs the startup checks when it is built, so every test fails if one
of them fails or is not decided within its time limit.

The random interactions and the comparisons with CIME use a sample, and in the slow tests
(--all) more interactions and every compset.
"""

import itertools
import logging
import os
import random
import time
from types import MappingProxyType, SimpleNamespace

import pytest

from ProConPy.kernel.engine import Engine
from ProConPy.kernel.session import INVALID, NOT_WAITING, UNDECIDED
from ProConPy.kernel.spec import (BoolVar, Choice, NumericVar, OneOfVar, SomeOfVar, Spec, When,
                                  stages)
from ProConPy.kernel.views import describe
from visualCaseGen import derived
from visualCaseGen.initialize import initialize
from visualCaseGen.pipeline import DESCRIPTIONS, TITLES, stage_text
from visualCaseGen.specs.cime_catalog import CLASSES
from visualCaseGen.specs.constraints import constraints
from visualCaseGen.specs.variables import NEW, NONE
from test_catalog_compile import (STANDARD, custom_grid_cases, custom_grids_in_cime,
                                  used_entries)

# do not show logger output
logger = logging.getLogger()
logger.setLevel(logging.CRITICAL)

#: The numbers that the interactions try for the numeric variables of the stages.
NUMBERS = MappingProxyType({
    "OCN_NX": (2, 4, 8, 90, 360, 1, 10_000), "OCN_NY": (2, 4, 8, 90, 360, 1, 10_000),
    "OCN_LENX": (360.0, 90.0, 0.0, 400.0), "OCN_LENY": (90.0, 160.0, 180.0, 0.0, 200.0),
    "T_REF": (10.0, -5.0, 41.0), "LND_DOM_PFT": (0, 15, 78, -1, 79),
    "LND_SOIL_COLOR": (0, 10, 20, -1, 21), "LND_STD_ELEV": (0.0, 100.0, -1.0),
    "LND_MAX_SAT_AREA": (0.0, 0.5, 1.0, 1.5)})

#: The stages that wait for a confirmation.
CONFIRMED = ("NewOceanGrid", "MeshMaskModifier", "Fsurdat", "RunoffToOceanMapping",
             "WaveInputFiles", "Launch")

#: The stages that get their defaults when they become active.
AUTO_DEFAULTS = ("MeshMaskModifier", "Launch")

#: The stages that the earlier choices may determine.
SKIPPED_IF_IMPLIED = ("ComponentPhysics", "ComponentOptions", "AtmosphereGrid", "OceanGridMode",
                      "OceanGrid", "LandGrid", "RunoffGrid", "GlacierGrid", "WaveGridMode",
                      "WaveGrid")

#: The variables that no stage asks.
IN_NO_STAGE = ("ICE_GRID", "MASK_GRID", "ROF_OCN_MAPPING_RMAX", "ROF_OCN_MAPPING_FOLD")


@pytest.fixture(scope="module")
def cesm():
    """Return a session of the CESM spec and its catalog, as initialize gives them."""
    session, catalog = initialize(os.environ.get("CESMROOT"), engine="kernel")
    return SimpleNamespace(session=session, catalog=catalog, spec=session.spec)


@pytest.fixture
def session(cesm):
    """Return the session of the module, reverted to its first stage."""
    cesm.session.revert("ComponentSet")
    return cesm.session


@pytest.fixture(params=["sample", pytest.param("all", marks=pytest.mark.slow)])
def every(request):
    """Return a function that keeps every tenth item, or in the slow tests every item."""
    if request.param == "all":
        return list
    return lambda items: list(items)[::10]


# What a session tries for a variable


def candidates(session, name, rng=None):
    """Return the values that interactions try for a variable of a stage.

    These are all values of a OneOfVar or a BoolVar; for a SomeOfVar, no option, each option
    alone, and some pairs of options that can be chosen; the numbers of NUMBERS; and a word or
    a path.
    """
    variable = session.spec.variable(name)
    if isinstance(variable, OneOfVar):
        return list(variable.values)
    if isinstance(variable, BoolVar):
        return [True, False]
    if isinstance(variable, SomeOfVar):
        options = [o for o in variable.values if o != NONE]
        row = session.validities([name])[name]
        pairs = list(itertools.combinations([o for o in options if row[o]], 2))
        if rng is not None:
            rng.shuffle(pairs)
        return ([frozenset({NONE})] + [frozenset({o}) for o in options]
                + [frozenset(p) for p in pairs[:5]])
    if isinstance(variable, NumericVar):
        return list(NUMBERS[name])
    return ["grid1"] if variable.word_only else ["/glade/derecho/scratch/case"]


def shown(session, name, values):
    """Return the validity of each value of a variable, as the session shows it."""
    if isinstance(session.spec.variable(name), OneOfVar):
        row = session.validities([name])[name]
        return {value: row[value] for value in values}
    return {value: session.valid(name, value) for value in values}


def stage_of(session, name):
    """Return the stage of the pipeline with a name."""
    return next(s for s in stages(session.spec.pipeline) if s.name == name)


def drive(session, values, until=None):
    """Answer the active stages, with the given values and the first valid value of any other
    variable, and confirm the stages that wait for it, until stage until is active or the
    session is complete."""
    for _ in range(200):
        active = session.active
        if active is None or active == until:
            return
        unassigned = [n for n in stage_of(session, active).variables
                      if n not in session.configuration]
        if not unassigned:
            assert session.confirm(active), active
            continue
        name = unassigned[0]
        if name in values:
            value = values[name]
        else:
            options = candidates(session, name)
            value = next(v for v, valid in shown(session, name, options).items() if valid)
        result = session.assign(name, value)
        assert result, describe(session, result)
    raise AssertionError("the session did not reach the stage")


# The pipeline


def test_pipeline(cesm):
    """The pipeline has 29 stages, 18 Whens of which 10 are in 5 Choices, 6 stages that wait for
    a confirmation, 2 of which get their defaults when they become active, and 10 that are
    skipped when implied; each stage has a title and a description. The encoding keeps no
    formula as written."""
    def nodes(pipeline):
        for node in pipeline:
            yield node
            if isinstance(node, When):
                yield from nodes(node.pipeline)
            elif isinstance(node, Choice):
                yield from nodes(node.whens)

    pipeline = cesm.spec.pipeline
    all_nodes = list(nodes(pipeline))
    choices = [n for n in all_nodes if isinstance(n, Choice)]
    order = stages(pipeline)
    assert len(order) == 29
    assert sum(isinstance(n, When) for n in all_nodes) == 18
    assert (len(choices), sum(len(c.whens) for c in choices)) == (5, 10)
    assert tuple(s.name for s in order if "require-confirm" in s.policy) == CONFIRMED
    assert tuple(s.name for s in order if "auto-defaults" in s.policy) == AUTO_DEFAULTS
    assert {s.name for s in order if "skip-if-implied" in s.policy} == set(SKIPPED_IF_IMPLIED)
    in_stages = {n for s in order for n in s.variables}
    assert {v.name for v in cesm.spec.variables} - in_stages == set(IN_NO_STAGE)
    assert set(TITLES) == set(DESCRIPTIONS) == {s.name for s in order}
    assert cesm.session.engine.encoding.kept == ()


# The stages that wait for a confirmation


def confirm_after_values(session, stage, values):
    """At an active stage that waits for a confirmation, check that the defaults of a stage with
    auto-defaults are applied, set its variables and check that the stage stays active until it
    is confirmed."""
    assert session.active == stage
    names = stage_of(session, stage).variables
    if "auto-defaults" in stage_of(session, stage).policy:
        defaults = {n: session.spec.variable(n).default for n in names}
        assert {n: d for n, d in defaults.items() if d is not None} == {
            n: v for n, v in session.choices.items() if n in names}
    for name in names:
        if any(n not in session.configuration for n in names):
            assert session.confirm(stage).reason == NOT_WAITING
        assert session.assign(name, values[name]), name
    assert session.active == stage and session.status(stage) == "active"
    assert session.confirm(stage)
    assert session.status(stage) == "closed" and session.active != stage


#: The values of a new ocean grid and a modified land grid.
NEW_GRID = MappingProxyType({
    "CUSTOM_GRID_PATH": "/glade/derecho/scratch/grids/mygrid", "OCN_GRID_EXTENT": "Global",
    "OCN_CYCLIC_X": True, "OCN_NX": 90, "OCN_NY": 90, "OCN_LENX": 360.0, "OCN_LENY": 160.0,
    "CUSTOM_OCN_GRID_NAME": "mygrid", "OCN_IC_MODE": "Simple", "T_REF": 10.0,
    "INPUT_MASK_MESH": "/glade/mesh.nc", "LAND_MASK": "/glade/mask.nc", "LAT_VAR_NAME": "lats",
    "LON_VAR_NAME": "lons", "LAT_DIM_NAME": "lsmlat", "LON_DIM_NAME": "lsmlon",
    "INPUT_FSURDAT": "/glade/fsurdat.nc", "FSURDAT_AREA_SPEC": "mask_file:/glade/mask.nc",
    "FSURDAT_IDEALIZED": False, "LND_DOM_PFT": 1, "LND_SOIL_COLOR": 10, "LND_STD_ELEV": 0.0,
    "LND_MAX_SAT_AREA": 0.0, "LND_INCLUDE_NONVEG": False,
    "CASEROOT": "/glade/derecho/scratch/cases/case1"})


def test_confirmed_stages_wait_until_confirmed(cesm, session):
    """Each stage that runs a tool stays active, with all its variables set, until the user
    confirms it. Two sessions reach the six stages: MOM6 and WW3 with a new ocean grid that
    the waves follow and a modified land grid, and CLM without an ocean model."""
    def alias(models):
        """Return the first compset that a session can choose with models of some classes."""
        row = session.validities(["COMPSET_ALIAS"])["COMPSET_ALIAS"]
        return next(s.alias for s in cesm.catalog.compsets if row[s.alias] and all(
            s.components[c][0] in m for c, m in models.items()))

    standard = {**STANDARD, "GRID_MODE": "Custom", "LND_GRID_MODE": "Modified"}
    drive(session, standard, until="StandardCompset")
    coupled = alias({"OCN": ["mom"], "WAV": ["ww3"], "LND": ["clm"], "ROF": ["mosart", "rtm"]})
    drive(session, {**standard, "COMPSET_ALIAS": coupled, "OCN_GRID_MODE": "Create New"},
          until="NewOceanGrid")
    confirm_after_values(session, "NewOceanGrid", NEW_GRID)
    drive(session, {**NEW_GRID, "LND_GRID_MODE": "Modified"}, until="Fsurdat")
    assert stage_text(session, "LandGrid")[0] == "Base Land Grid"
    confirm_after_values(session, "Fsurdat", NEW_GRID)
    drive(session, {}, until="RunoffToOceanMapping")
    confirm_after_values(session, "RunoffToOceanMapping", {})
    drive(session, {"WAV_GRID_MODE": "Custom Ocean Grid"}, until="WaveInputFiles")
    confirm_after_values(session, "WaveInputFiles", {})
    drive(session, {}, until="Launch")
    confirm_after_values(session, "Launch", {**NEW_GRID, "MACHINE": cesm.catalog.machines[0]})
    assert session.active is None
    # The new ocean grid gives the ice, mask and wave grids, by its name
    names = derived.names(session, cesm.catalog)
    assert names["CUSTOM_OCN_GRID"] == names["CUSTOM_WAV_GRID"] == "mygrid"
    grid = derived.grid_long_name(session, cesm.catalog)
    assert "_oi%mygrid_" in grid and "_w%mygrid_" in grid and grid.endswith("_m%mygrid"), grid
    # CLM without an ocean model: the mesh mask modifier
    session.revert("ComponentSet")
    drive(session, standard, until="StandardCompset")
    land_only = alias({"LND": ["clm"], "OCN": ["socn"]})
    drive(session, {**standard, "COMPSET_ALIAS": land_only}, until="MeshMaskModifier")
    confirm_after_values(session, "MeshMaskModifier", NEW_GRID)


def test_glacier_grid_of_a_custom_grid(cesm, session):
    """A custom grid asks for the glacier grid where the ice sheets of the compset allow more
    than one, and the grid long name has the one chosen. With the Antarctic ice sheet, the
    glacier grid is implied, so the stage does not stop."""
    custom = {**STANDARD, "GRID_MODE": "Custom"}
    drive(session, {**custom, "COMPSET_ALIAS": "I1850Clm50SpG"}, until="GlacierGrid")
    row = session.validities(["GLC_GRID"])["GLC_GRID"]
    assert sorted(g for g, valid in row.items() if valid) == ["gris20", "gris4"]
    drive(session, {"GLC_GRID": "gris20"})
    assert "_g%gris20_" in derived.grid_long_name(session, cesm.catalog)
    session.revert("ComponentSet")
    drive(session, {**custom, "COMPSET_ALIAS": "I1850Clm50SpGa"})
    assert "GLC_GRID" not in session.choices and session.configuration["GLC_GRID"] == "ais8"
    assert "_g%ais8_" in derived.grid_long_name(session, cesm.catalog)


# Random interactions


def check_state(session, counts):
    """Check the invariants of a state: the choices and the configuration are consistent, the
    configuration equals settling from scratch, a skipped stage has no choices, and each
    unassigned variable of the active stage has a value shown as valid."""
    for values in (session.choices, session.configuration):
        answer = session.engine.consistent(values)
        counts["undecided"] += answer is None
        assert answer is not False, ("inconsistent", dict(values))
    assert session.settle() == session._settled
    for stage in stages(session.spec.pipeline):
        if session.status(stage.name) == "skipped":
            assert not set(stage.variables) & set(session.choices)
    if session.active is None:
        return
    for name in stage_of(session, session.active).variables:
        if name not in session.configuration:
            answers = shown(session, name, candidates(session, name)).values()
            counts["undecided"] += None in answers and True not in answers
            assert True in answers or None in answers, ("dead end", session.active, name)


def step(session, rng, counts):
    """Make one random transition and check what it returns: no value shown as valid is
    refused, and a refused value was shown as invalid. Return the time of the transition."""
    active, roll = session.active, rng.random()
    stage = stage_of(session, active)
    unassigned = [n for n in stage.variables if n not in session.configuration]
    start = None
    if roll < 0.03:
        reached = [s.name for s in stages(session.spec.pipeline)
                   if session.status(s.name) in ("closed", "active")]
        target = rng.choice(reached)
        start = time.perf_counter()
        closed = session.status(target) == "closed"
        result = session.reopen(target) if closed and rng.random() < 0.5 \
            else session.revert(target)
        assert result or result.reason == UNDECIDED, result
    elif roll < 0.05 and stage.variables:
        start = time.perf_counter()
        result = session.clear(rng.choice(stage.variables))
        assert result or result.reason == UNDECIDED, result
    elif roll < 0.07:
        start = time.perf_counter()
        result = session.apply_defaults(active)
        assert result or result.reason == UNDECIDED, result
    elif not unassigned or roll < 0.09:
        waiting = ("require-confirm" in stage.policy or session.reopened == active) \
            and not unassigned
        start = time.perf_counter()
        result = session.confirm(active)
        assert bool(result) == waiting or result.reason == UNDECIDED, result
    else:
        name = rng.choice(unassigned)
        values = candidates(session, name, rng)
        validity = shown(session, name, values)
        valid = [v for v, answer in validity.items() if answer is True]
        # Mostly a value shown as valid, sometimes any value
        value = rng.choice(valid if valid and roll >= 0.15 else values)
        start = time.perf_counter()
        result = session.assign(name, value)
        if result:
            assert validity[value] is True, (name, value)
        elif result.reason != UNDECIDED:
            counts["refused"] += 1
            assert result.reason == INVALID and validity[value] is False, (result, value)
    seconds = time.perf_counter() - start
    counts["undecided"] += not result and result.reason == UNDECIDED
    return seconds


def random_interactions(session, interactions, seed, times=None):
    """Run random interactions from the first stage, each session until it is complete, and
    return the counts. The time of each transition is added to times, if given."""
    rng = random.Random(seed)
    counts = dict(interactions=0, sessions=0, completed=0, refused=0, undecided=0)
    while counts["interactions"] < interactions:
        session.revert("ComponentSet")
        counts["sessions"] += 1
        check_state(session, counts)
        while session.active is not None and counts["interactions"] < interactions:
            seconds = step(session, rng, counts)
            if times is not None:
                times.append(seconds)
            counts["interactions"] += 1
            check_state(session, counts)
        counts["completed"] += session.active is None
    return counts


@pytest.mark.parametrize("interactions, seed", [
    (60, 20261110), pytest.param(1_500, 20261111, marks=pytest.mark.slow)],
    ids=["sample", "all"])
def test_random_interactions(session, interactions, seed):
    """Random interactions that choose mostly among the valid values reach Launch and complete
    the session, with no dead end and no valid value refused. The slow test makes 1,500
    interactions, which take about a quarter of an hour on a compute node."""
    counts = random_interactions(session, interactions, seed)
    print(f"\n{counts}")
    assert counts["completed"] >= 1 and counts["undecided"] == 0


# Derived names


def configured(spec, engine, configuration):
    """Return a stand-in for a session with a configuration, whose implied values come from an
    engine."""
    return SimpleNamespace(spec=spec, configuration=configuration,
                           implied=lambda names: engine.implied(dict(configuration), names))


def test_compset_long_names_of_the_catalog(cesm):
    """The compset long name of each catalog compset is CIME's, as a standard compset and as
    a custom compset with the same start time, physics and options. A custom compset has no
    parts beyond the seven classes, which 14 catalog long names have (e.g., _BGC%BPRP)."""
    spec, catalog = cesm.spec, cesm.catalog
    suffixed = 0
    for compset in catalog.compsets:
        standard = {"COMPSET_MODE": "Standard", "COMPSET_ALIAS": compset.alias}
        assert derived.compset_long_name(configured(spec, None, standard), catalog) \
            == compset.lname
        custom = {"COMPSET_MODE": "Custom", "INITTIME": compset.inittime}
        for c in CLASSES:
            _, physics, options = compset.components[c]
            custom[f"COMP_{c}_PHYS"] = physics
            custom[f"COMP_{c}_OPTION"] = frozenset(options or [NONE])
        name = derived.compset_long_name(configured(spec, None, custom), catalog)
        suffixed += name != compset.lname
        assert name == compset.lname or compset.lname.startswith(name + "_"), compset.alias
    if catalog.tag.startswith("cesm3_0_beta09"):
        assert suffixed == 14


#: Custom compsets with their long names, as the user chooses them: start time, then per
#: class the model, the physics and the options.
CUSTOM_COMPSETS = (
    ("2000_DATM%JRA_SLND_CICE_MOM6_SROF_SGLC_WW3",
     ("2000", ("datm", "DATM", {"JRA"}), ("slnd", "SLND", {NONE}), ("cice", "CICE", {NONE}),
      ("mom", "MOM6", {NONE}), ("srof", "SROF", {NONE}), ("sglc", "SGLC", {NONE}),
      ("ww3", "WW3", {NONE}))),
    ("2000_CAM60_CLM50%SP_CICE%PRES_DOCN%DOM_MOSART%FLOOD_SGLC_DWAV%CLIMO",
     ("2000", ("cam", "CAM60", {NONE}), ("clm", "CLM50", {"SP"}), ("cice", "CICE", {"PRES"}),
      ("docn", "DOCN", {"DOM"}), ("mosart", "MOSART", {"FLOOD"}), ("sglc", "SGLC", {NONE}),
      ("dwav", "DWAV", {"CLIMO"}))),
    ("2000_CAM60_CLM50%SP_CICE_MOM6_MOSART_SGLC_WW3",
     ("2000", ("cam", "CAM60", {NONE}), ("clm", "CLM50", {"SP"}), ("cice", "CICE", {NONE}),
      ("mom", "MOM6", {NONE}), ("mosart", "MOSART", {NONE}), ("sglc", "SGLC", {NONE}),
      ("ww3", "WW3", {NONE}))),
    ("2000_CAM%HS94_SLND_SICE_SOCN_SROF_SGLC_SWAV",
     ("2000", ("cam", "Specialized", {"HS94"}), ("slnd", "SLND", {NONE}),
      ("sice", "SICE", {NONE}), ("socn", "SOCN", {NONE}), ("srof", "SROF", {NONE}),
      ("sglc", "SGLC", {NONE}), ("swav", "SWAV", {NONE}))),
)


@pytest.mark.parametrize("lname, choices", CUSTOM_COMPSETS, ids=[c[0] for c in CUSTOM_COMPSETS])
def test_compset_long_names_of_custom_compsets(cesm, session, lname, choices):
    """A custom compset chosen in a session has the long name that CIME reads: a specialized
    CAM physics is written CAM, e.g., CAM%HS94."""
    inittime, *components = choices
    values = {"COMPSET_MODE": "Custom", "INITTIME": inittime}
    for c, (model, physics, options) in zip(CLASSES, components):
        values.update({f"COMP_{c}": model, f"COMP_{c}_PHYS": physics,
                       f"COMP_{c}_OPTION": frozenset(options)})
    drive(session, values, until="Grid")
    assert derived.compset_long_name(session, cesm.catalog) == lname
    assert derived.names(session, cesm.catalog)["COMPSET_LNAME"] == lname


def test_grid_long_names_of_custom_grids(cesm, every, tmp_path):
    """The grid long name of a custom grid is the one that CIME resolves for the grid that the
    case creator writes. The grids are those of a compatible resolution, which the relational
    constraints may exclude (e.g., T31 with CAM), so the grids that the user did not choose are
    implied by the tables alone."""
    spec, catalog = cesm.spec, cesm.catalog
    relational = {c.name for c in constraints({x.name: x for x in spec.variables}, catalog)}
    tables_only = Spec(spec.variables, [c for c in spec.constraints if c.name not in relational],
                       spec.tables, spec.pipeline)
    engine = Engine(tables_only)
    cases = custom_grid_cases(catalog, every(catalog.compsets))
    grids_object = custom_grids_in_cime(catalog, cases, tmp_path)
    for i, (compset, _, chosen) in enumerate(cases):
        sigma = {**STANDARD, "COMPSET_ALIAS": compset.alias, "GRID_MODE": "Custom",
                 "OCN_GRID_MODE": "Standard", "WAV_GRID_MODE": "Standard", **chosen}
        theirs = grids_object._read_config_grids(f"custom_{i}", compset.lname)
        assert derived.grid_long_name(configured(tables_only, engine, sigma), catalog) \
            == theirs, compset.alias
    print(f"\n{len(cases)} custom grids checked")
    assert cases


def test_grid_long_names_of_resolutions(cesm, every):
    """The grid long name of a resolution is the one that CIME resolves for the compset, for
    the first three resolutions of each compset that a session can choose."""
    spec, catalog = cesm.spec, cesm.catalog
    engine = cesm.session.engine
    row = engine.validities(STANDARD, ["COMPSET_ALIAS"])["COMPSET_ALIAS"]
    checked = 0
    for compset in every(catalog.compsets):
        if not row[compset.alias]:
            continue
        sigma = {**STANDARD, "COMPSET_ALIAS": compset.alias, "GRID_MODE": "Standard"}
        grids = engine.validities(sigma, ["GRID"])["GRID"]
        aliases = [a for a, entry in used_entries(catalog, compset.lname).items()
                   if entry and grids.get(a)]
        for alias in aliases[:3]:
            theirs = catalog.cime._grids_obj._read_config_grids(alias, compset.lname)
            given = configured(spec, engine, {**sigma, "GRID": alias})
            assert derived.grid_long_name(given, catalog) == theirs, (compset.alias, alias)
            checked += 1
    print(f"\n{checked} resolutions checked")
    assert checked


def test_tooltips(cesm, session):
    """Tooltips describe the options of the variables, from CIME's descriptions."""
    catalog = cesm.catalog
    aliases = derived.tooltips(session, catalog, "COMPSET_ALIAS")
    assert set(aliases) == {s.alias for s in catalog.compsets}
    assert derived.tooltips(session, catalog, "GRID_MODE")["Custom"] == "Construct a custom grid"
    options = derived.tooltips(session, catalog, "COMP_OCN_OPTION")
    assert options[NONE] == "no modifiers" and "DOM" in options
    assert NEW in derived.tooltips(session, catalog, "OCN_GRID")
    assert derived.tooltips(session, catalog, "GLC_GRID")["gris20"] == "20-km Greenland grid"
    assert derived.tooltips(session, catalog, "CASEROOT") == {}
