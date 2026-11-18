"""Tests that the CESM tables say what CIME says, on the catalogs of CESMROOT.

The comparisons with CIME use every tenth compset, and in the slow tests (--all) every
compset, which takes minutes.
"""

import glob
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest
import z3

from ProConPy.config_var import ConfigVar, cvars
from ProConPy.csp_solver import csp
from ProConPy.kernel._encoding import encode
from ProConPy.kernel.engine import Engine
from ProConPy.kernel.spec import Constraint, Spec, Stage
from ProConPy.stage import Stage as LegacyStage
from visualCaseGen.cime_interface import CIME_interface
from visualCaseGen.initialize_configvars import initialize_configvars
from visualCaseGen.initialize_stages import initialize_stages
from visualCaseGen.initialize_widgets import initialize_widgets
from visualCaseGen.specs.catalog import search
from visualCaseGen.specs.cime_catalog import (CLASSES, NULL, Catalog, physics_text,
                                              sorted_branches)
from visualCaseGen.specs.options import set_options
from visualCaseGen.specs.relational_constraints import get_relational_constraints
from visualCaseGen.specs.tables import long_name_parts, tables
from visualCaseGen.specs.variables import NEW, NONE, variables
from test_spec_constraints import compared_literals, declarations


#: The keys of the grid variables in CIME's grid long names.
GRID_KEYS = MappingProxyType({"ATM_GRID": "a", "LND_GRID": "l", "OCN_GRID": "oi",
                              "ICE_GRID": "oi", "ROF_GRID": "r", "GLC_GRID": "g",
                              "WAV_GRID": "w", "MASK_GRID": "m"})

# Messages of the relational constraints that exclude compsets
_AQUAPLANET = ("Core2 forcing can only be used with T62 grid.",
               "Custom grids can only be generated when MOM6 and/or CLM are selected.",
               "When in aquaplanet mode, the ocean grid must be set to f09, f19, or f45")

#: The compsets that no configuration allows in the cesm3_0_beta09 catalog, each with messages
#: that its explanation includes.
INVALID = MappingProxyType({
    "ADAQP3": _AQUAPLANET, "ADAQPFILE": _AQUAPLANET, "ADESP": _AQUAPLANET,
    "ADESP_TEST": _AQUAPLANET, "ADSOMAQP": _AQUAPLANET,
    "AIAF": ("DOCN%IAF (interannual) is not implemented in CDEPS docn.",),
    "QPC7": ("CAM7 LT/MT/WA/WX physics only have initial conditions for spectral element (ne*) "
             "and MPAS grids.", _AQUAPLANET[1], _AQUAPLANET[2]),
    "QPSCAMC5": ("SCAM (single-column CAM) only works with the spectral element dycore, i.e., an "
                 "ne* grid.", _AQUAPLANET[1], _AQUAPLANET[2]),
    "S": ("At least one component must be an active or a data model",)})

#: The compsets that run both ice sheets, in the cesm3_0_beta09 catalog.
TWO_ICE_SHEETS = ("I1850Clm50SpGag", "I1850Clm50SpRsGag", "I1850Clm60SpGag",
                  "I1850Clm60SpRsGag", "T1850Gag")

#: The resolutions with the glacier grid ais8:gris4, i.e., the component grids ais8 and gris4.
AIS8_GRIS4 = ("f09_g17_ais8gris4", "f09_t232_ais8gris4", "f09_t233_ais8gris4",
              "f10_f10_ais8gris4_mg37", "ne30pg3_g17_ais8gris4", "ne30pg3_t232_ais8gris4",
              "ne30pg3_t233_ais8gris4")

#: The start of an assignment where the compset is chosen from the catalog.
STANDARD = MappingProxyType({"COMPSET_MODE": "Standard", "SUPPORT_LEVEL": "All",
                             **{f"COMP_{c}_FILTER": "any" for c in CLASSES}})


def load():
    """Return CIME, the catalog, the variables, the tables and the relational constraints.

    The relational constraints are the ones of the legacy specs, over the legacy variables,
    so the legacy variables, widgets and stages are initialized first.
    """
    ConfigVar.reboot()
    LegacyStage.reboot()
    cime = CIME_interface()
    initialize_configvars(cime)
    initialize_widgets(cime)
    initialize_stages(cime)
    set_options(cime)
    legacy = get_relational_constraints(cvars)
    csp.initialize(cvars, legacy, LegacyStage.first())
    relational = [Constraint(f"relational constraint {i}", formula, message)
                  for i, (formula, message) in enumerate(legacy.items())]
    catalog = Catalog(cime)
    # The values that the relational constraints compare the variables with
    extra = {}
    for name, literals in compared_literals(relational).items():
        if name.endswith("_OPTION"):
            extra[name] = sorted({e for literal in literals for e in literal.split("%") if e})
        else:
            extra[name] = sorted(literals)
    v, added = variables(catalog, extra)
    t, c = tables(catalog, v)
    return SimpleNamespace(cime=cime, catalog=catalog, variables=v, added=added, tables=t,
                           constraints=c, relational=relational)


def require_beta09(cesm):
    """Skip a test of counts that hold for the cesm3_0_beta09 catalog only."""
    if not cesm.catalog.tag.startswith("cesm3_0_beta09"):
        pytest.skip(f"counts of the cesm3_0_beta09 catalog, not of {cesm.catalog.tag}")


def full_spec(cesm, relational=True):
    """Return the spec of the tables, with or without the relational constraints."""
    variables = list(cesm.variables.values())
    constraints = list(cesm.constraints)
    if relational:
        variables += [d for d in declarations(cesm.relational) if d.name not in cesm.variables]
        constraints = cesm.relational + constraints
    return Spec(variables, constraints, cesm.tables, [Stage("All", [x.name for x in variables])])


@pytest.fixture(scope="module")
def cesm():
    return load()


@pytest.fixture(params=["sample", pytest.param("all", marks=pytest.mark.slow)])
def every(request):
    """Return a function that keeps every tenth item, or in the slow tests every item."""
    if request.param == "all":
        return list
    return lambda items: list(items)[::10]


def compset_values(cesm, compset):
    """Return the substitution that gives the compset's start time, physics and options."""
    v = cesm.variables
    pairs = [(v["INITTIME"], z3.StringVal(compset.inittime))]
    for c in CLASSES:
        _, physics, options = compset.components[c]
        pairs.append((v[f"COMP_{c}_PHYS"], z3.StringVal(physics)))
        subset = z3.EmptySet(z3.StringSort())
        for option in options or [NONE]:
            subset = z3.SetAdd(subset, z3.StringVal(option))
        pairs.append((v[f"COMP_{c}_OPTION"], subset))
    return pairs


def value(formula, pairs):
    """Return the truth value of a formula after a substitution, or the simplified formula."""
    result = z3.simplify(z3.substitute(formula, *pairs))
    return True if z3.is_true(result) else False if z3.is_false(result) else result


def regexes(catalog):
    """Return every regex of the resolutions, the default-grid rules and the custom grids."""
    found = {e.compset for e in catalog.entries} | {e.not_compset for e in catalog.entries}
    found |= {rx for _, rx, _ in catalog.defaults}
    for domains in catalog.domains.values():
        for d in domains.values():
            found |= {d.compset_constr, d.not_compset_constr}
    return sorted(rx for rx in found if rx)


def used_entries(catalog, lname):
    """Return, for each alias, the entry that CIME uses for a compset: its first compatible
    entry, or None when that entry is a dropped one."""
    used = {}
    for entry, dropped in catalog.all_entries:
        if entry.alias not in used and compatible(entry, lname):
            used[entry.alias] = None if dropped else entry
    return used


def compatible(entry, lname):
    """Return True if CIME's regexes make a compset compatible with a resolution entry."""
    return ((not entry.compset or re.search(entry.compset, lname) is not None)
            and (not entry.not_compset or re.search(entry.not_compset, lname) is None))


def grid_parts(lname):
    """Return the grids of a grid long name by key, e.g., {"a": "0.9x1.25", "oi": ...}."""
    return dict(re.findall(r"([a-z]+)%(.*?)(?=_[a-z]+%|$)", lname))


def test_long_names_are_written_as_cime_writes_them(cesm):
    v = cesm.variables
    for compset in cesm.catalog.compsets:
        text = compset.inittime
        for c in CLASSES:
            _, physics, options = compset.components[c]
            ordered = [o for o in v[f"COMP_{c}_OPTION"].values if o in options]
            text += "_" + physics_text(physics) + "".join("%" + o for o in ordered)
        assert compset.lname == text or compset.lname.startswith(text + "_"), compset.alias


def test_compiled_regexes_match_cime(cesm, every):
    parts = long_name_parts(cesm.variables)
    formulas = {rx: search(rx, parts) for rx in regexes(cesm.catalog)}
    mismatches = []
    for compset in every(cesm.catalog.compsets):
        pairs = compset_values(cesm, compset)
        for rx, formula in formulas.items():
            if value(formula, pairs) != (re.search(rx, compset.lname) is not None):
                mismatches.append((compset.alias, rx))
    print(f"\n{len(formulas)} regexes checked")
    assert mismatches == []


def test_resolutions_match_cime(cesm, every):
    v = cesm.variables
    resolutions = [c for c in cesm.constraints if c.name.startswith("resolutions: ")]
    mismatches, pairs_checked = [], 0
    for compset in every(cesm.catalog.compsets):
        pairs = compset_values(cesm, compset) + [(v["GRID_MODE"], z3.StringVal("Standard"))]
        # The resolution formulas with the compset put in, over GRID and the grids only
        formulas = [value(c.formula, pairs) for c in resolutions]
        aliases = {e.alias for e in cesm.catalog.entries}
        used = {a: e for a, e in used_entries(cesm.catalog, compset.lname).items() if e}
        for alias in aliases - set(used):
            if value(formulas[0], [(v["GRID"], z3.StringVal(alias))]) is not False:
                mismatches.append((compset.alias, alias, "compatible"))
        for entry in used.values():
            pairs_checked += 1
            theirs = grid_parts(cesm.cime._grids_obj._read_config_grids(entry.alias,
                                                                         compset.lname))
            given = [(v["GRID"], z3.StringVal(entry.alias))]
            given += [(v[name], z3.StringVal(theirs[key])) for name, key in GRID_KEYS.items()]
            wrong = [c.name for c, f in zip(resolutions, formulas) if value(f, given) is not True]
            if wrong:
                mismatches.append((compset.alias, entry.alias, wrong))
    print(f"\n{pairs_checked} compatible pairs checked")
    assert mismatches == []


def custom_grid_cases(catalog, compsets):
    """Return the custom grids that a user would choose for compsets, each as (compset, the
    grids that the case creator must write by CIME's grid name, the grid variables chosen).

    The grids are those of the first resolution compatible with the compset. Compsets with a
    stub atmosphere, with no compatible resolution, or whose written grids would be null are
    left out. The written grids include the glacier grid, which the case creator does not
    write yet (see tables._t5).
    """
    cases = []
    for compset in compsets:
        # With a stub atmosphere, the tables copy the resolved atmosphere grid, null, where the
        # case creator copies the user's choice (see test_custom_grids_need_mom6_or_clm)
        if compset.components["ATM"][0] == "satm":
            continue
        entry = next((e for e in used_entries(catalog, compset.lname).values() if e), None)
        if entry is None:
            continue
        # The grids that the user would choose: those of a compatible resolution
        grids = grid_parts(catalog.cime._grids_obj._read_config_grids(entry.alias,
                                                                      compset.lname))
        model = {c: compset.components[c][0] for c in CLASSES}
        physics = {c: compset.components[c][1] for c in CLASSES}
        written = {"atm": grids["a"],
                   "lnd": grids["l"] if model["LND"] == "clm" else grids["a"],
                   "ocnice": grids["a"] if physics["OCN"] == "DOCN" else grids["oi"]}
        # The case creator writes null for a stub runoff, and no glacier or wave grid for a
        # stub glacier or wave
        written["rof"] = NULL if model["ROF"] == "srof" else grids["r"]
        if model["GLC"] != "sglc":
            written["glc"] = grids["g"]
        if model["WAV"] != "swav":
            written["wav"] = grids["w"]
        if any(grid == NULL for name, grid in written.items()
               if not (name == "rof" and model["ROF"] == "srof")):
            continue
        chosen = {"ATM_GRID": written["atm"]}
        if physics["OCN"] != "DOCN" and model["OCN"] != "socn":
            chosen["OCN_GRID"] = written["ocnice"]
        if model["LND"] == "clm":
            chosen["LND_GRID"] = written["lnd"]
        if model["ROF"] != "srof":
            chosen["ROF_GRID"] = written["rof"]
        if "glc" in written:
            chosen["GLC_GRID"] = written["glc"]
        if "wav" in written:
            chosen["WAV_GRID"] = written["wav"]
        cases.append((compset, written, chosen))
    return cases


def custom_grids_in_cime(catalog, cases, directory):
    """Return CIME's grids object for a copy of the grid files, in a directory, with one
    resolution per case, named custom_<i>, with the grids of custom_grid_cases."""
    from CIME.XML.grids import Grids

    source = Path(catalog.cime._grids_obj.filename)
    for path in glob.glob(str(source.parent / "*_nuopc.xml")):
        shutil.copy(path, directory)
    resolutions = Path(directory) / Path(catalog.resolutions_file).name
    tree = ET.parse(resolutions)
    for i, (_, written, _) in enumerate(cases):
        node = ET.SubElement(tree.getroot(), "model_grid", attrib={"alias": f"custom_{i}"})
        for name, grid in written.items():
            ET.SubElement(node, "grid", attrib={"name": name}).text = grid
    tree.write(resolutions)
    return Grids(infile=str(Path(directory) / source.name), comp_interface="nuopc")


def test_custom_grids_match_cime(cesm, every, tmp_path):
    """A custom grid, written as the case creator must write it, glacier grid included,
    resolves in CIME to the grids that the tables imply."""
    engine = Engine(full_spec(cesm, relational=False))
    cases = custom_grid_cases(cesm.catalog, every(cesm.catalog.compsets))
    grids_object = custom_grids_in_cime(cesm.catalog, cases, tmp_path)
    mismatches = []
    for i, (compset, written, chosen) in enumerate(cases):
        theirs = grid_parts(grids_object._read_config_grids(f"custom_{i}", compset.lname))
        sigma = {**STANDARD, "COMPSET_ALIAS": compset.alias, "GRID_MODE": "Custom",
                 "OCN_GRID_MODE": "Standard", "WAV_GRID_MODE": "Standard", **chosen}
        expected = {name: theirs[key] for name, key in GRID_KEYS.items()}
        if not engine.consistent({**sigma, **expected}):
            mismatches.append((compset.alias, written, expected))
            continue
        # The grids that the user did not choose follow from the rest
        rest = [name for name in GRID_KEYS if name not in chosen]
        implied = engine.implied(sigma, rest)
        if implied != {name: expected[name] for name in rest}:
            mismatches.append((compset.alias, written, expected, implied))
    print(f"\n{len(cases)} custom grids checked")
    assert cases and mismatches == []


def test_custom_grid_of_a_stub_runoff_with_a_data_wave(cesm):
    """CIME's default-grid rules give a data wave the runoff grid rx1 after giving a stub runoff
    null, but the case creator writes null for a stub runoff, which CIME keeps."""
    engine = Engine(full_spec(cesm, relational=False))
    components = {"ATM": ("datm", "DATM", {"GSWP3v1"}), "LND": ("clm", "CLM50", {"SP"}),
                  "ICE": ("sice", "SICE", {NONE}), "OCN": ("socn", "SOCN", {NONE}),
                  "ROF": ("srof", "SROF", {NONE}), "GLC": ("sglc", "SGLC", {NONE}),
                  "WAV": ("dwav", "DWAV", {"CLIMO"})}
    sigma = {"COMPSET_MODE": "Custom", "INITTIME": "2000", "GRID_MODE": "Custom",
             "OCN_GRID_MODE": "Standard", "WAV_GRID_MODE": "Standard"}
    for c, (model, physics, options) in components.items():
        sigma.update({f"COMP_{c}": model, f"COMP_{c}_PHYS": physics, f"COMP_{c}_OPTION": options})
    assert engine.consistent(sigma)
    assert engine.implied(sigma, ["ROF_GRID"]) == {"ROF_GRID": NULL}


def test_custom_grids_need_mom6_or_clm(cesm):
    """The compsets whose custom grid the tables resolve unlike the case creator, since a land
    other than clm copies the resolved atmosphere grid, cannot have a custom grid."""
    require_beta09(cesm)
    engine = Engine(full_spec(cesm))
    for alias in ("A1850DLND", "ADWAV", "T1850Gg", "T1850Ga", "T1850Gag"):
        assert engine.valid({**STANDARD, "COMPSET_ALIAS": alias}, "GRID_MODE", "Custom") is False


def test_custom_grid_conditions_do_not_depend_on_the_run(cesm):
    """The regexes of the custom grids are written with sorted branches, the same in every
    run."""
    for domains in cesm.catalog.domains.values():
        for d in domains.values():
            assert d.compset_constr == sorted_branches(d.compset_constr)
            assert d.not_compset_constr == sorted_branches(d.not_compset_constr)


def test_new_ocean_grid(cesm):
    """A new ocean grid is "(new)": the ocean grid of a custom grid is "(new)" exactly when
    the ocean grid mode is Create New."""
    engine = Engine(full_spec(cesm, relational=False))
    alias = next(s.alias for s in cesm.catalog.compsets if s.components["OCN"][0] == "mom")
    sigma = {**STANDARD, "COMPSET_ALIAS": alias, "GRID_MODE": "Custom"}
    implied = engine.implied({**sigma, "OCN_GRID_MODE": "Create New"}, ["OCN_GRID", "ICE_GRID"])
    assert implied == {"OCN_GRID": NEW, "ICE_GRID": NEW}, alias
    assert engine.valid({**sigma, "OCN_GRID_MODE": "Standard"}, "OCN_GRID", NEW) is False


def test_two_ice_sheet_compsets_get_their_resolutions(cesm):
    """A grid name that joins component grids with ":" is kept, so the compsets that run both
    ice sheets have the resolutions that give them ais8:gris4, and a custom grid gives them
    ais8:gris4 too."""
    require_beta09(cesm)
    engine = Engine(full_spec(cesm))
    compsets = {s.alias: s for s in cesm.catalog.compsets}
    for alias in TWO_ICE_SHEETS:
        sigma = {**STANDARD, "COMPSET_ALIAS": alias, "GRID_MODE": "Standard"}
        grids = engine.validities(sigma, ["GRID"])["GRID"]
        assert sorted(g for g, valid in grids.items() if valid) == list(AIS8_GRIS4), alias
        # Custom grids need MOM6 or CLM (see test_custom_grids_need_mom6_or_clm)
        sigma = {**STANDARD, "COMPSET_ALIAS": alias}
        models = {c: compsets[alias].components[c][0] for c in ("LND", "OCN")}
        if models["LND"] != "clm" and models["OCN"] != "mom":
            assert engine.valid(sigma, "GRID_MODE", "Custom") is False
        else:
            implied = engine.implied({**sigma, "GRID_MODE": "Custom"}, ["GLC_GRID"])
            assert implied == {"GLC_GRID": "ais8:gris4"}, alias


def test_encoding_keeps_no_atom(cesm):
    encoding = encode(full_spec(cesm), z3.Context())
    assert encoding.kept == ()


def test_invalid_compsets_and_their_reasons(cesm):
    require_beta09(cesm)
    spec = full_spec(cesm)
    engine = Engine(spec)
    row = engine.validities(STANDARD, ["COMPSET_ALIAS"])["COMPSET_ALIAS"]
    assert {alias for alias, valid in row.items() if not valid} == set(INVALID)
    messages = {c.name: c.message for c in cesm.relational}
    for alias, expected in INVALID.items():
        explanation = engine.explain(STANDARD, "COMPSET_ALIAS", alias)
        reasons = {messages[name] for kind, name in explanation.assertions if name in messages}
        assert set(expected) <= reasons, alias


def test_catalog_writes_its_files(cesm, tmp_path):
    catalog = cesm.catalog
    full_spec(cesm).write(tmp_path / "spec", header=catalog.header())
    catalog.write_csv(tmp_path / "catalog")
    assert "CESMROOT" in (tmp_path / "spec" / "SPEC.txt").read_text()
    dropped = (tmp_path / "catalog" / "dropped_resolutions.csv").read_text().splitlines()
    assert len(dropped) == len(catalog.dropped) + 1


def test_catalog_reports(cesm):
    require_beta09(cesm)
    catalog = cesm.catalog
    # At least the model grids of the checkout: Create Case adds the custom grids it makes
    assert len(catalog.entries) + len(catalog.dropped) >= 263
    assert len(catalog.dropped) == 22
    assert set(AIS8_GRIS4) <= {e.alias for e in catalog.entries}
    assert len(catalog.unreachable_entries()) == 4
    # create_newcase refuses AA: DLND's description does not list LCPL
    assert [alias for alias, _ in catalog.rejected] == ["AA"]
    assert "No description found for comp_class lnd" in catalog.rejected[0][1]
    assert all("_" not in o for options in catalog.options.values() for o in options)
    assert {m: mode for m, mode in catalog.modifier_modes.items() if mode != "*"} == {
        "datm": "1", "clm": "1", "dlnd": "1", "dice": "1", "docn": "1", "mizuroute": "?",
        "drof": "1", "cism": "+", "dglc": "1", "dwav": "1"}
    assert catalog.inittimes[:4] == ["2000", "HIST", "1850", "2010"]
    assert cesm.variables["INITTIME"].values == tuple(catalog.inittimes)
    start_times = next(t for t in cesm.tables if t.name == "custom compset start times")
    assert len(start_times.rows) == 12
    assert cesm.added == {"COMP_LND": ["slim"], "ROF_GRID": ["r8th"],
                          "COMP_ATM_OPTION": ["DABIP04"], "WAV_GRID": ["wtx0.66v1"],
                          "COMP_OCN_OPTION": ["SST_AQUAP"]}
