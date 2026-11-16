"""Tests for the plan of a new case and the tools of a custom grid that the plan reads.

The tests of the plan check the ccs_config entries of a custom grid, the glacier grid among
them, the grids set by xmlchange, a plan that stops at an error, and the text that the plans of
several configurations print, against a record. CESM is stood in for by a small tree with the
two ccs_config files, so nothing of a CESM checkout is changed. The tests of the tools check
that they load no widgets, and how the fsurdat modifier's matrix is set.
"""

import contextlib
import dataclasses
import io
import os
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import xarray as xr

from visualCaseGen import custom_grid_layout as layout
from visualCaseGen.case_plan import execute, plan, restore_ccs_config, show

#: The ccs_config files of the stand-in CESM tree.
ALIASES = ('<?xml version="1.0"?>\n<grids>\n  <model_grid alias="f09_f09">\n'
           '    <grid name="atm">0.9x1.25</grid>\n  </model_grid>\n</grids>\n')
DOMAINS = '<?xml version="1.0"?>\n<grid_data>\n  <domain name="0.9x1.25"/>\n</grid_data>\n'


@pytest.fixture
def cime(tmp_path):
    """A stand-in for CIME's interface over a tree with the two ccs_config files."""
    (tmp_path / "cesm" / "ccs_config").mkdir(parents=True)
    (tmp_path / "cesm" / "ccs_config" / "modelgrid_aliases_nuopc.xml").write_text(ALIASES)
    (tmp_path / "cesm" / "ccs_config" / "component_grids_nuopc.xml").write_text(DOMAINS)
    return SimpleNamespace(srcroot=str(tmp_path / "cesm"), cimeroot=str(tmp_path / "cime"),
                           machine="derecho", project_required={},
                           get_mesh_path=lambda comp, grid: f"/meshes/{comp}/{grid}.nc",
                           clm_flanduse={})


def custom_grid(tmp_path, **values):
    """Return the configuration of a standard compset with a glacier model on a custom grid
    of standard component grids. A name without a value gives None."""
    config = defaultdict(lambda: None, {
        "CASEROOT": str(tmp_path / "case"), "MACHINE": "derecho", "NINST": 1,
        "COMPSET_MODE": "Standard", "COMPSET_ALIAS": "I1850Clm50SpG", "INITTIME": "1850",
        "GRID_MODE": "Custom", "CUSTOM_GRID_PATH": str(tmp_path / "mygrid"),
        "OCN_GRID_MODE": "Standard", "LND_GRID_MODE": "Standard", "COMP_OCN": "docn",
        "COMP_ICE": "cice", "COMP_WAV": "swav", "CUSTOM_ATM_GRID": "0.9x1.25",
        "CUSTOM_LND_GRID": "0.9x1.25", "CUSTOM_OCN_GRID": "0.9x1.25",
        "CUSTOM_ROF_GRID": "r05", "CUSTOM_GLC_GRID": "gris20"})
    config.update(values)
    return config


def grids(entry):
    """Return the component grids of a <model_grid> entry, in order."""
    return [(grid.get("name"), grid.text) for grid in entry.findall("grid")]


def test_the_written_alias_has_the_glacier_grid(tmp_path, cime):
    """A custom grid's <model_grid> entry has its glacier grid after the runoff grid, and
    executing the plan writes it to modelgrid_aliases_nuopc.xml and keeps a backup, which
    restore_ccs_config puts back."""
    case_plan = plan(custom_grid(tmp_path), cime)
    assert case_plan.error is None
    assert any("--res mygrid" in line for step in case_plan.steps for line in step.lines)
    assert grids(case_plan.entries[0]) == [("atm", "0.9x1.25"), ("lnd", "0.9x1.25"),
                                           ("ocnice", "0.9x1.25"), ("rof", "r05"),
                                           ("glc", "gris20")]
    # Run the steps before create_newcase, i.e., the ccs_config edits
    steps = case_plan.steps[:next(i for i, s in enumerate(case_plan.steps)
                                  if any("create_newcase" in line for line in s.lines))]
    execute(dataclasses.replace(case_plan, steps=tuple(steps)), io.StringIO())
    aliases = ET.parse(f"{cime.srcroot}/ccs_config/modelgrid_aliases_nuopc.xml").getroot()
    written = next(e for e in aliases.findall("model_grid") if e.get("alias") == "mygrid")
    assert grids(written)[-1] == ("glc", "gris20")
    restore_ccs_config(cime)
    assert ET.parse(f"{cime.srcroot}/ccs_config/modelgrid_aliases_nuopc.xml").getroot().find(
        "model_grid[@alias='mygrid']") is None


@pytest.mark.parametrize("glacier", [None, "null", "missing"])
def test_no_glacier_grid_without_one(tmp_path, cime, glacier):
    """Without a glacier grid, i.e., none, null, or no such value in the configuration, the
    entry has no glc grid, and the printed component grids do not name one."""
    config = custom_grid(tmp_path, CUSTOM_GLC_GRID=glacier)
    if glacier == "missing":
        del config["CUSTOM_GLC_GRID"]
    case_plan = plan(config, cime)
    assert [name for name, _ in grids(case_plan.entries[0])] == ["atm", "lnd", "ocnice", "rof"]
    out = io.StringIO()
    show(case_plan, out)
    assert "glc grid" not in out.getvalue() and "--res mygrid" in out.getvalue()


def new_ocean_grid(tmp_path, attempt_id="ab12cd"):
    """Write the files of a new ocean grid that the plan reads, and return its values."""
    grid_path, name = tmp_path / "mygrid", "panama"
    for path in (layout.esmf_mesh_file(grid_path, name, attempt_id),
                 layout.supergrid_file(grid_path, name, attempt_id)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    xr.Dataset(attrs={"min_depth": 10.0, "max_depth": 2000.0}).to_netcdf(
        layout.topo_file(grid_path, name, attempt_id))
    xr.Dataset({"dz": ("nk", np.ones(20))}).to_netcdf(
        layout.vgrid_file(grid_path, name, attempt_id))
    return dict(OCN_GRID_MODE="Create New", CUSTOM_OCN_GRID_NAME=name, MB_ATTEMPT_ID=attempt_id,
                OCN_NX=60, OCN_NY=30, OCN_LENX=360.0, OCN_LENY=160.0, OCN_CYCLIC_X="True",
                OCN_IC_MODE="Simple", T_REF=10.0, COMP_OCN="mom", COMP_ICE="sice")


def test_grids_set_by_xmlchange_include_the_glacier_grid(tmp_path, cime):
    """When ccs_config is not written, the grids of a new ocean grid are set by xmlchange after
    create_newcase, the glacier grid among them."""
    config = custom_grid(tmp_path, **new_ocean_grid(tmp_path))
    case_plan = plan(config, cime, add_grids_to_ccs_config=False)
    out = io.StringIO()
    show(case_plan, out)
    text = out.getvalue()
    assert "--res USER_RES" in text and "./xmlchange OCN_GRID=panama" in text
    assert text.index("./xmlchange ROF_GRID=r05") < text.index("./xmlchange GLC_GRID=gris20")
    assert "NIGLOBAL = 60" in text and "MINIMUM_DEPTH = 10.0" in text and "NK = 20" in text


#: The folder of the recorded plans, one file per configuration of recorded_configurations.
RECORDED = Path(__file__).parent / "data" / "case_plans"
#: The names of the configurations whose plans are recorded.
RECORDED_NAMES = ("standard_grid", "custom_grid_of_standard_grids",
                  "new_ocean_grid_with_cice_ww3_and_initial_conditions_file",
                  "modified_land_without_mom6", "grids_by_xmlchange", "modified_land_by_xmlchange",
                  "new_runoff_map")


def recorded_configurations(tmp_path, cime):
    """Return the configurations whose plans are recorded, by name, each with the keyword
    arguments of its plan. The files that the plans read are written under tmp_path, and the
    land use time series file of 0.9x1.25 is added to cime."""
    grid_path, new_grid = tmp_path / "mygrid", new_ocean_grid(tmp_path)
    for path in (layout.wav_dir(grid_path) / "ww3_grid.inp",
                 layout.clm_tool_output(grid_path, "0.9x1.25", "mesh_mask_modifier"),
                 layout.clm_tool_output(grid_path, "0.9x1.25", "fsurdat_modifier"),
                 tmp_path / "landuse.nc"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    cime.clm_flanduse = {"0.9x1.25": str(tmp_path / "landuse.nc")}
    standard = defaultdict(lambda: None, {
        "CASEROOT": str(tmp_path / "case"), "MACHINE": "derecho", "PROJECT": "P0001",
        "PECOUNT": "M", "NINST": 2, "COMPSET_MODE": "Standard", "COMPSET_ALIAS": "B1850",
        "GRID_MODE": "Standard", "GRID": "f09_g17"})
    # A transient custom compset, whose start time comes from its long name
    modified_land = {"LND_GRID_MODE": "Modified", "INPUT_MASK_MESH": "/inputs/mesh.nc",
                     "COMPSET_MODE": "Custom", "INITTIME": None,
                     "COMPSET_LNAME": "HIST_DATM%GSWP3v1_CLM50%SP_SICE_DOCN%DOM_MOSART_SGLC_SWAV"}
    return {
        "standard_grid": (standard, {}),
        "custom_grid_of_standard_grids": (custom_grid(tmp_path), {}),
        "new_ocean_grid_with_cice_ww3_and_initial_conditions_file": (custom_grid(tmp_path, **{
            **new_grid, "COMP_ICE": "cice", "COMP_WAV": "ww3", "NINST": 2,
            "WAV_GRID_MODE": "Custom Ocean Grid", "OCN_IC_MODE": "From File",
            "TEMP_SALT_Z_INIT_FILE": "/inputs/ts.nc", "IC_PTEMP_NAME": "ptemp",
            "IC_SALT_NAME": "salt"}), {}),
        "modified_land_without_mom6": (custom_grid(tmp_path, **modified_land), {}),
        # On another machine than CIME's, with a standard wave grid
        "grids_by_xmlchange": (custom_grid(tmp_path, **{
            **new_grid, "MACHINE": "casper", "COMP_WAV": "ww3", "WAV_GRID_MODE": "Standard",
            "CUSTOM_WAV_GRID": "wgx3v7"}), {"add_grids_to_ccs_config": False}),
        # Its plan stops with an error, since apply_lnd_grid_xmlchanges takes a modified land
        # grid only when the grids are added to ccs_config
        "modified_land_by_xmlchange": (custom_grid(tmp_path, **modified_land),
                                       {"add_grids_to_ccs_config": False}),
        "new_runoff_map": (custom_grid(tmp_path, **new_grid,
                                       ROF_OCN_MAPPING_STATUS="CUSTOM:/maps/nn.nc,/maps/sm.nc"),
                           {}),
    }


def printed(case_plan, tmp_path):
    """Return what show prints for a plan, to its output and to the standard output, then the
    error it raises, if any, and the plan's ccs_config entries, with tmp_path written <tmp>."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            show(case_plan, out)
        except Exception as error:
            print(f"raises {type(error).__name__}: {error}")
    for entry in case_plan.entries:
        print(ET.tostring(entry, encoding="unicode"), file=out)
    return out.getvalue().replace(str(tmp_path), "<tmp>")


@pytest.mark.parametrize("name", RECORDED_NAMES)
def test_a_plan_prints_as_recorded(tmp_path, cime, name):
    """A plan prints the text recorded for its configuration in data/case_plans, so that a
    change of the plan's code that changes what it prints is seen. With the environment
    variable RECORD_PLANS set, the test records the text instead."""
    config, options = recorded_configurations(tmp_path, cime)[name]
    text = printed(plan(config, cime, **options), tmp_path)
    recorded = RECORDED / f"{name}.txt"
    if os.environ.get("RECORD_PLANS"):
        recorded.parent.mkdir(parents=True, exist_ok=True)
        recorded.write_text(text)
    assert text == recorded.read_text()


def test_a_plan_stops_at_its_error(tmp_path, cime):
    """A plan that cannot be completed prints the steps before the error and raises it."""
    config = custom_grid(tmp_path, OCN_GRID_MODE="Create New", CUSTOM_OCN_GRID_NAME="panama",
                         CUSTOM_GRID_PATH=str(tmp_path / "nowhere"))
    case_plan = plan(config, cime)
    assert "does not exist" in str(case_plan.error)
    out = io.StringIO()
    with pytest.raises(RuntimeError, match="nowhere does not exist"):
        show(case_plan, out)
    assert "Creating case..." in out.getvalue()


def test_the_case_creator_keeps_the_traceback_of_a_failure(tmp_path, cime):
    """A failed Show Commands of the case creator tool gives the error as its message and the
    traceback as its details, for an issue report."""
    from visualCaseGen.tools.case_creator import CaseCreator
    config = custom_grid(tmp_path, OCN_GRID_MODE="Create New", CUSTOM_OCN_GRID_NAME="panama",
                         CUSTOM_GRID_PATH=str(tmp_path / "nowhere"))
    result = CaseCreator(cime).run("show", config, lambda text: None, None)
    assert not result.ok and "nowhere does not exist" in result.message
    assert result.details.startswith("Traceback") and "RuntimeError" in result.details


def test_the_tools_and_the_plan_load_no_widgets():
    """The tools of a custom grid, the case creator and its plan, and the configuration of a
    session load no user-interface library, and importing them changes no logging."""
    import subprocess
    import sys
    code = (
        "import logging, sys\n"
        "root = (list(logging.getLogger().handlers), logging.getLogger().level)\n"
        "import visualCaseGen.case_plan, visualCaseGen.configuration, visualCaseGen.presentation\n"
        "from visualCaseGen.tools import (case_creator, clm_modifiers, mom6_forge, runoff_map,\n"
        "                                 ww3_input)\n"
        "names = ('ipywidgets', 'traitlets', 'ipyfilechooser', 'ProConPy.config_var')\n"
        "print(sorted(n for n in names if n in sys.modules))\n"
        "print(root == (list(logging.getLogger().handlers), logging.getLogger().level))\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            check=True)
    assert result.stdout.split("\n")[:2] == ["[]", "True"], result.stdout


def test_the_fsurdat_matrix_is_set_cell_by_cell(tmp_path):
    """A cell of the fsurdat matrix is set by its row and month, and the tool's configuration
    file has the monthly values of each row. A changed cell asks for a new run, and Start over
    (reset) puts the matrix back."""
    from visualCaseGen.tools.clm_modifiers import FsurdatModifier
    tool = FsurdatModifier(str(tmp_path))
    matrix = tool.fields({})[0]
    assert matrix.rows == ("lai", "sai", "hgt_top", "hgt_bot") and len(matrix.columns) == 12
    before = tool.snapshot({})
    assert tool.set_field("FSURDAT_MATRIX/lai/2", "4.5") is None
    assert tool.snapshot({}) != before
    assert "not a number" in tool.set_field("FSURDAT_MATRIX/sai/1", "much")
    assert "no field" in tool.set_field("FSURDAT_MATRIX/lai/13", "1")
    config = {"INPUT_FSURDAT": "/in.nc", "FSURDAT_IDEALIZED": "True",
              "FSURDAT_AREA_SPEC": "coords:-20.0,20.0,0.0,360.0", "LND_DOM_PFT": 14,
              "LND_SOIL_COLOR": 10, "LND_STD_ELEV": 0.0, "LND_MAX_SAT_AREA": 0.0,
              "LND_INCLUDE_NONVEG": "True"}
    text = tool.config_text(config, Path("/out.nc"))
    assert "lai = 3.0 4.5 3.0" in text and "lnd_lat_1 = -20.0" in text
    assert "landmask_file = UNSET" in text and "dom_pft = 14" in text
    tool.reset()
    assert tool.snapshot({}) == before
