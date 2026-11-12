"""Tests for the engine argument of initialize()."""

import inspect
import os

import pytest

from ProConPy.csp_solver import csp
from ProConPy.kernel.session import Session
from visualCaseGen.cime_interface import CIME_interface
from visualCaseGen.initialize import ENGINES, initialize
from visualCaseGen.specs.cime_catalog import Catalog


def test_engine_names():
    assert ENGINES == ("legacy", "kernel")


def test_initialize_signature():
    params = list(inspect.signature(initialize).parameters.values())
    assert [p.name for p in params] == ["cesmroot", "engine"]
    assert params[0].default is None
    assert params[1].default == ENGINES[0]


def test_kernel_engine_gives_a_session_and_its_catalog():
    session, catalog = initialize(os.environ.get("CESMROOT"), engine="kernel")
    assert isinstance(session, Session) and isinstance(catalog, Catalog)
    assert session.active == "ComponentSet"


def test_unknown_engine_rejected():
    with pytest.raises(ValueError, match="Unknown engine"):
        initialize(engine="no-such-engine")


def test_default_engine_initializes():
    # Positional cesmroot and the default engine, as the GUI calls it
    cime = initialize(os.environ.get("CESMROOT"))
    assert isinstance(cime, CIME_interface)
    assert csp.initialized
