"""Options, markers and fixtures shared by the tests. A fixture imports what it needs when it
runs, so that the kernel's tests, which load neither a toolkit nor visualCaseGen, can share
this file."""

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--all", action="store_true", default=False, help="run slow tests"
    )


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: mark test as slow to run")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--all"):
        # --all given in cli: do not skip slow tests
        return
    skip_slow = pytest.mark.skip(reason="need --all option to run")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip_slow)


@pytest.fixture
def widget_errors_raise(monkeypatch):
    """Let an exception raised by a widget's click handler fail the test, rather than be
    logged by ipywidgets (see tests.frontend_model.raise_widget_errors)."""
    from tests.frontend_model import raise_widget_errors
    raise_widget_errors(monkeypatch.setattr)


@pytest.fixture(scope="session")
def cesm():
    """CIME's catalogs (catalog), the CESM spec (spec), and controller(**kwargs), which
    returns the controller of a new session of the spec, as the GUI makes it; kwargs are
    further arguments of kernel_controller, e.g., loop."""
    from types import SimpleNamespace

    from ProConPy.kernel.engine import Engine
    from ProConPy.kernel.session import Session
    from visualCaseGen.cime_interface import CIME_interface
    from visualCaseGen.kernel_gui import kernel_controller
    from visualCaseGen.specs.cesm_spec import cesm_spec
    from visualCaseGen.specs.cime_catalog import Catalog

    catalog = Catalog(CIME_interface())
    spec = cesm_spec(catalog)

    def controller(**kwargs):
        return kernel_controller(Session(spec, Engine(spec)), catalog, **kwargs)

    return SimpleNamespace(catalog=catalog, spec=spec, controller=controller)
