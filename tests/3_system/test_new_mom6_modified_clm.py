#!/usr/bin/env python3
"""A custom compset with MOM6 and CLM, a new MOM6 grid and a modified land grid.

Unlike test_custom_f2000_new_mom6_grid_modified_clm_grid in test_f2000_custom_grid.py, whose
compset is B1850C_LTso and whose fsurdat area comes from a land mask file, the compset is the
custom 2000_CAM60_CLM50%SP_CICE_MOM6_MOSART_SGLC_SWAV, the atmosphere and base land grids are
0.9x1.25, and the fsurdat area is given by coordinates, -20 to 20 degrees of latitude, as a user
enters them in the area widget. The ocean initial conditions are simple (T_REF 10.0, as in
test_custom_mom6_grid). A runoff to ocean map is generated, so the notebook's flat bathymetry
gets a land strip, as a user edits it: an ocean without a coast has nowhere to take the
runoff."""

import os
import shutil
import tempfile
import time
from pathlib import Path

import pytest

from ProConPy.config_var import ConfigVar, cvars
from ProConPy.stage import Stage
from ProConPy.csp_solver import csp
from visualCaseGen.cime_interface import CIME_interface
from visualCaseGen.initialize_configvars import initialize_configvars
from visualCaseGen.initialize_widgets import initialize_widgets
from visualCaseGen.initialize_stages import initialize_stages
from visualCaseGen.specs.options import set_options
from visualCaseGen.specs.relational_constraints import get_relational_constraints
from visualCaseGen.custom_widget_types.mom6_forge_launcher import MOM6ForgeLauncher
from visualCaseGen.custom_widget_types.clm_modifier_launcher import FsurdatModifierLauncher
from visualCaseGen.custom_widget_types.runoff_mapping_generator import RunoffMappingGenerator
from visualCaseGen.custom_widget_types.case_creator_widget import CaseCreatorWidget
from tests.utils import pick_runoff_grid_r05, safe_create_case

base_temp_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "temp"))

#: The choices of the scenario, in the order the stages ask them.
COMPONENTS = dict(ATM="cam", LND="clm", ICE="cice", OCN="mom", ROF="mosart", GLC="sglc",
                  WAV="swav")
OPTIONS = dict(ATM="(none)", LND="SP", ICE="(none)", OCN="(none)", ROF="(none)")
NEW_OCEAN_GRID = dict(OCN_GRID_EXTENT="Global", OCN_CYCLIC_X="True", OCN_NX=60, OCN_NY=30,
                      OCN_LENX=360.0, OCN_LENY=160.0, CUSTOM_OCN_GRID_NAME="custom_ocn_grid")
#: A notebook cell that gives the flat bathymetry a coast: a land strip along the western edge.
#: Without a coast, the runoff to ocean map has nowhere to send the runoff.
LAND_STRIP = ("# A land strip along the western edge, so that runoff reaches a coast\n"
              "depth = topo.depth.values.copy()\n"
              "depth[:, :10] = 0.0\n"
              "topo.depth = depth")

FSURDAT = dict(FSURDAT_IDEALIZED="True", LND_DOM_PFT=14, LND_SOIL_COLOR=10, LND_STD_ELEV=0.0,
               LND_MAX_SAT_AREA=0.0, LND_INCLUDE_NONVEG="True")


def widget_of(cls):
    """Return the widget of a class among the active stage's children."""
    widget = Stage.active()._widget._main_body.children[-1]
    assert isinstance(widget, cls), type(widget)
    return widget


@pytest.mark.slow
def test_custom_cam60_new_mom6_grid_modified_clm_grid():
    ConfigVar.reboot()
    Stage.reboot()
    cime = CIME_interface()
    if cime.machine not in ["derecho", "casper"]:
        pytest.skip("This test is only for the derecho and casper machines")
    initialize_configvars(cime)
    initialize_widgets(cime)
    initialize_stages(cime)
    set_options(cime)
    csp.initialize(cvars, get_relational_constraints(cvars), Stage.first())

    cvars["COMPSET_MODE"].value = "Custom"
    assert Stage.active().title.startswith("Time Period")
    cvars["INITTIME"].value = "2000"
    for c, model in COMPONENTS.items():
        cvars[f"COMP_{c}"].value = model
    assert Stage.active().title.startswith("Component Physics")
    cvars["COMP_ATM_PHYS"].value = "CAM60"
    cvars["COMP_LND_PHYS"].value = "CLM50"
    assert Stage.active().title.startswith("Component Options")
    for c, option in OPTIONS.items():
        cvars[f"COMP_{c}_OPTION"].value = option
    assert cvars["COMPSET_LNAME"].value == "2000_CAM60_CLM50%SP_CICE_MOM6_MOSART_SGLC_SWAV"

    assert Stage.active().title.startswith("2. Grid")
    cvars["GRID_MODE"].value = "Custom"
    with tempfile.TemporaryDirectory(dir=base_temp_dir) as temp_grid_path:
        cvars["CUSTOM_GRID_PATH"].value = temp_grid_path
        cvars["CUSTOM_ATM_GRID"].value = "0.9x1.25"
        assert Stage.active().title.startswith("Ocean Grid Mode")
        cvars["OCN_GRID_MODE"].value = "Create New"
        assert Stage.active().title.startswith("Custom Ocean")
        for name, value in NEW_OCEAN_GRID.items():
            cvars[name].value = value

        launcher = widget_of(MOM6ForgeLauncher)
        launcher._on_btn_launch_clicked(b=None)
        import nbformat
        from nbconvert.preprocessors import ExecutePreprocessor
        name = cvars["CUSTOM_OCN_GRID_NAME"].value
        attempt_id = cvars["MB_ATTEMPT_ID"].value
        nb_path = Path("mom6_forge_notebooks") / f"mom6_forge_{name}_{attempt_id}.ipynb"
        assert nb_path.exists(), nb_path
        nb = nbformat.read(nb_path, as_version=4)
        # As a user edits the bathymetry: a coast after the flat bottom
        index = next(i for i, cell in enumerate(nb.cells) if "topo.set_flat" in cell.source)
        nb.cells.insert(index + 1, nbformat.v4.new_code_cell(LAND_STRIP))
        ExecutePreprocessor(timeout=600, kernel_name="python3").preprocess(
            nb, {"metadata": {"path": str(nb_path.parent)}})
        launcher._on_btn_confirm_completion_clicked(b=None)

        assert Stage.active().title.startswith("New Ocean Grid Initial Conditions")
        cvars["OCN_IC_MODE"].value = "Simple"
        assert Stage.active().title.startswith("Simple Initial Conditions")
        cvars["T_REF"].value = 10.0

        assert Stage.active().title.startswith("Land Grid Mode")
        cvars["LND_GRID_MODE"].value = "Modified"
        assert Stage.active().title.startswith("Base Land Grid")
        cvars["CUSTOM_LND_GRID"].value = "0.9x1.25"
        assert Stage.active().title.startswith("fsurdat")
        assert cvars["INPUT_FSURDAT"].value is not None, "INPUT_FSURDAT should be auto-filled"
        # The area by corner coordinates, as a user enters it: the mode, then each coordinate.
        # A script that sets the coords: text instead makes the widget assign it again.
        area = cvars["FSURDAT_AREA_SPEC"]._widget
        area._mode_selector.value = "Via corner coordinates"
        area._mode_selector._property_lock = {"value": area._mode_selector.value}
        area._mode_selector._property_lock = {}
        area._south.value = -20.0
        area._north.value = 20.0
        assert cvars["FSURDAT_AREA_SPEC"].value == "coords:-20.0,20.0,0.0,360.0"
        for name, value in FSURDAT.items():
            cvars[name].value = value
        widget_of(FsurdatModifierLauncher)._on_launch_clicked(b=None)

        pick_runoff_grid_r05()
        assert Stage.active().title.startswith("Runoff to Ocean Mapping")
        generator = widget_of(RunoffMappingGenerator)
        generator.on_btn_generate_new_clicked(b=None)
        generator.on_btn_run_generate_clicked(b=None)
        assert cvars["ROF_OCN_MAPPING_STATUS"].value.startswith("CUSTOM:")

        assert Stage.active().title.startswith("3. Launch")
        launch_stage = Stage.active()
        with tempfile.TemporaryDirectory(dir=base_temp_dir) as temp_case_path:
            pass
        cvars["CASEROOT"].value = temp_case_path
        case_creator = launch_stage._widget._main_body.children[-1]
        assert isinstance(case_creator, CaseCreatorWidget)
        cvars["PROJECT"].value = "12345"
        safe_create_case(cime.srcroot, case_creator)
        time.sleep(5)
        os.remove(nb_path)
        shutil.rmtree(temp_case_path)
