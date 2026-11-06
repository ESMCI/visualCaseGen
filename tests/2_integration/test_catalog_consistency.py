#!/usr/bin/env python3
"""Regression tests for specification issues found by simulated sessions over the CESM stage tree.
"Old:" describes the behaviour on 7c3bb5c, where every case fails except the two controls
(Specialized with stub components; r05mz with mosart)."""

import logging

import pytest
from z3 import BoolVal

from ProConPy.config_var import ConfigVar, cvars
from ProConPy.stage import Stage
from ProConPy.dev_utils import ConstraintViolation
from ProConPy.csp_solver import csp
from visualCaseGen.cime_interface import CIME_interface
from visualCaseGen.initialize_configvars import initialize_configvars
from visualCaseGen.initialize_widgets import initialize_widgets
from visualCaseGen.initialize_stages import initialize_stages
from visualCaseGen.specs.options import set_options
from visualCaseGen.specs.relational_constraints import get_relational_constraints

logging.getLogger().setLevel(logging.CRITICAL)


@pytest.fixture(scope="module")
def cime():
    return CIME_interface()


@pytest.fixture
def session(cime):
    """A fresh configuration session."""
    ConfigVar.reboot()
    Stage.reboot()
    initialize_configvars(cime)
    initialize_widgets(cime)
    initialize_stages(cime)
    set_options(cime)
    csp.initialize(cvars, get_relational_constraints(cvars), Stage.first())
    return cime


def state_is_sat():
    return csp.check_expression(BoolVal(True))


def custom(inittime, **models):
    """Start a custom compset with the given initialization time and component models."""
    cvars["COMPSET_MODE"].value = "Custom"
    cvars["INITTIME"].value = inittime
    for comp_class, model in models.items():
        cvars[f"COMP_{comp_class}"].value = model


def standard(cime):
    """Start a standard compset with all compsets listed."""
    cvars["COMPSET_MODE"].value = "Standard"
    cvars["SUPPORT_LEVEL"].value = "All"
    for comp_class in cime.comp_classes:
        cvars[f"COMP_{comp_class}_FILTER"].value = "any"


@pytest.mark.parametrize("stub", [False, True])
def test_specialized_cam_physics(session, stub):
    """Specialized CAM physics needs all other components stub. Old: with active components it was
    shown valid; once picked, every option of COMP_ATM_OPTION was ruled out (dead end)."""
    if stub:
        custom("2000", ATM="cam", LND="slnd", ICE="sice", OCN="socn", ROF="srof", GLC="sglc", WAV="swav")
    else:
        custom("2000", ATM="cam", LND="clm", ICE="cice", OCN="docn", ROF="mosart", GLC="sglc", WAV="swav")
    assert cvars["COMP_ATM_PHYS"]._options_validities["Specialized"] is stub
    if stub:
        cvars["COMP_ATM_PHYS"].value = "Specialized"
        cvars["COMP_ATM_OPTION"].value = "HS94"
    else:
        with pytest.raises(ConstraintViolation):
            cvars["COMP_ATM_PHYS"].value = "Specialized"
    assert state_is_sat()


@pytest.mark.parametrize("rof, ocn", [("mizuroute", "mom"), ("mosart", "docn")])
def test_r05mz_runoff_grid_only_for_mizuroute(session, rof, ocn):
    """Old: r05mz was forbidden outright, but with MOM6 and mizuRoute it is the only runoff grid the
    CESM grid catalog allows, so picking the custom grid mode made the state unsatisfiable."""
    custom("1850", ATM="cam", LND="clm", ICE="sice", OCN=ocn, ROF=rof, GLC="dglc", WAV="swav")
    assert csp.check_expression(cvars["CUSTOM_ROF_GRID"] == "r05mz") is (rof == "mizuroute")


def test_compset_alias_list_excludes_inconsistent_catalog_compsets(session):
    """Old: AIAF (DOCN%IAF, which CDEPS docn cannot run) and S (all stub) were offered; selecting AIAF
    assigned some components and then raised a ConstraintViolation from the alias tracker."""
    standard(session)
    aliases = set(cvars["COMPSET_ALIAS"].options)
    assert not {"AIAF", "S"} & aliases
    assert {"B1850C_LTso", "F2000climo", "GW_JRA", "FGRAYRAD", "WW3test"} <= aliases


@pytest.mark.parametrize("alias", ["WW3test", "FGRAYRAD"])
def test_compset_alias_assignment(session, alias):
    """Old: WW3test (WW3 with a stub ocean) was rejected by `ww3 -> COMP_OCN != socn` halfway through
    the alias tracker; FGRAYRAD (bare "CAM" physics, like FADIAB, FHS94, FKESSLER, FTJ16) made the
    tracker raise StopIteration."""
    standard(session)
    cvars["COMPSET_ALIAS"].value = alias
    assert cvars["COMPSET_LNAME"].value == session.compsets[alias].lname
    expected = {"WW3test": {"COMP_WAV": "ww3", "COMP_OCN": "socn"},
                "FGRAYRAD": {"COMP_ATM": "cam", "COMP_ATM_PHYS": "Specialized", "COMP_ATM_OPTION": "GRAYRAD"}}
    assert {var: cvars[var].value for var in expected[alias]} == expected[alias]
    assert state_is_sat()
