"""The GUI of visualCaseGen on the kernel engine, in a Jupyter notebook.

A KernelGUI owns its session, its catalog, its controller, its widgets and its log: nothing is
global, so several GUIs, and scripts with their own sessions, can run in one process. Its
startup is a sequence of named phases, shown as they run: the CIME interface, the catalog, the
spec, the encoding, the startup checks and the first screen. A phase that fails is shown with
its message and its traceback, and the user can try again.

The tools of the custom grids and the case creator can be left out, e.g., for a demo without
a CESM checkout: without tools, the case creator offers Show Commands only.

The path fields are file explorers of ipyfilechooser. If the notebook's environment does not
have it, the GUI uses the copy in the repository's external folder, which needs only ipywidgets.
"""

import asyncio
import importlib.util
import re
import sys
from pathlib import Path

from ProConPy.frontends.controller import Controller, Intent
from ProConPy.frontends.log import Log
from ProConPy.frontends.startup import Startup
from ProConPy.kernel.session import INVALID, Result
from ProConPy.kernel.views import describe

#: The text of the help view.
#: The loggers whose records the GUI's log keeps: at the log's level, those of ProConPy and
#: visualCaseGen, with the CIME interface, which logs under a name of its own, outside
#: "visualCaseGen"; at its own level, CIME's, e.g., warnings about its XML files.
LOGGERS = ("ProConPy", "visualCaseGen", "  cime_interface")
OTHER_LOGGERS = ("CIME",)

HELP = """visualCaseGen guides you through the configuration of a CESM case: the component set,
the grid, and the launch. Each stage shows its choices; the options that the earlier choices
exclude are muted, and a click on one says why. A click on the bar of a finished stage, or on
its name in the overview at the top, shows its choices; a change there asks first if it clears
later choices. A click on the bar of the current step goes back to it.

The log below keeps every message of this GUI. For bug reports or questions, please submit a
GitHub issue with the log's text: https://github.com/ESMCI/visualCaseGen/issues/new"""


def make_tools(session, catalog, tools=True, **case_creator):
    """Return the tool of each stage that has one.

    Parameters
    ----------
    session : Session
        The session of the CESM spec.
    catalog : Catalog
        CIME's catalogs.
    tools : bool
        False to leave out the tools of the custom grids and to let the case creator only
        show its commands.
    case_creator : dict
        Parameters of the case creator (see tools.case_creator.CaseCreator).
    """
    from visualCaseGen.tools.case_creator import CaseCreator
    cime = catalog.cime
    if not tools:
        return {"Launch": CaseCreator(cime, dry_run_only=True, **case_creator)}
    from visualCaseGen.tools.clm_modifiers import FsurdatModifier, MeshMaskModifier
    from visualCaseGen.tools.mom6_forge import MOM6Forge
    from visualCaseGen.tools.runoff_map import RunoffMap
    from visualCaseGen.tools.ww3_input import WW3Inputs

    def check(name, value):
        """Return why a smoothing parameter cannot take a value, or None."""
        if session.valid(name, value) is True:
            return None
        message = f"{name} cannot be {value}."
        explanation = session.explain(name, value)
        return describe(session, Result(False, INVALID, message, explanation))

    return {
        "NewOceanGrid": MOM6Forge(),
        "MeshMaskModifier": MeshMaskModifier(cime.srcroot),
        "Fsurdat": FsurdatModifier(cime.srcroot),
        "RunoffToOceanMapping": RunoffMap(cime, check),
        "WaveInputFiles": WW3Inputs(),
        "Launch": CaseCreator(cime, **case_creator),
    }


def frontend_parts(session, catalog, tools=True, **case_creator):
    """Return the tools, the presentation and the configuration of a session's frontend.

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    catalog : Catalog
        CIME's catalogs.
    tools : bool
        See make_tools.
    case_creator : dict
        Parameters of the case creator.
    """
    from visualCaseGen.configuration import SessionConfig
    from visualCaseGen.presentation import CesmPresentation
    tools_ = make_tools(session, catalog, tools, **case_creator)
    return dict(tools=tools_, presentation=CesmPresentation(catalog, tools_),
                config=SessionConfig(session, catalog))


def kernel_controller(session, catalog, tools=True, log=None, loop=None, **case_creator):
    """Return the controller of a frontend of an existing session of the CESM spec, with the
    tools, presentation and configuration that the GUI gives it."""
    return Controller(session, log=log, title="visualCaseGen", help_text=HELP, loop=loop,
                      **frontend_parts(session, catalog, tools, **case_creator))


def startup_phases(cesmroot=None, tools=True, case_creator=None):
    """Return the startup phases of a session of the CESM spec, its tools and its
    presentation."""
    case_creator = case_creator or {}

    def cime_interface(results):
        from visualCaseGen.cime_interface import CIME_interface
        try:
            results["cime"] = CIME_interface(cesmroot=cesmroot)
        except AssertionError as error:
            if not re.search(r"CESM|CIME", str(error)):
                raise
            # Say where the checkout is looked for, and how to give it
            raise RuntimeError(
                f"{str(error).rstrip('.')}. visualCaseGen looks for the CESM checkout in "
                f"cesmroot, else in the "
                f"CESMROOT environment variable, else next to visualCaseGen. Set CESMROOT to "
                f"your CESM checkout before starting, or start with "
                f'GUI(engine="kernel", cesmroot="<your CESM checkout>").') from error

    def catalog(results):
        from visualCaseGen.specs.cime_catalog import Catalog
        results["catalog"] = Catalog(results["cime"])

    def spec(results):
        from visualCaseGen.specs.cesm_spec import cesm_spec
        results["spec"] = cesm_spec(results["catalog"])

    def encoding(results):
        from ProConPy.kernel.engine import Engine
        results["engine"] = Engine(results["spec"])

    def checks(results):
        from ProConPy.kernel.session import Session
        results["new session"] = Session(results["spec"], results["engine"])

    def first_screen(results):
        session = results["new session"]
        results.update(frontend_parts(session, results["catalog"], tools, **case_creator),
                       session=session)

    return [("CIME interface", cime_interface), ("catalog", catalog), ("spec", spec),
            ("encoding", encoding), ("startup checks", checks), ("first screen", first_screen)]


def _running_loop():
    """Return the running event loop, e.g., the Jupyter kernel's, or None."""
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _find_file_chooser():
    """Let Python import ipyfilechooser from the repository's external folder if the
    environment does not have it, and the folder exists, i.e., in a checkout."""
    folder = Path(__file__).resolve().parents[1] / "external" / "ipyfilechooser"
    if importlib.util.find_spec("ipyfilechooser") is None and folder.is_dir():
        sys.path.append(str(folder))


class KernelGUI:
    """The GUI of visualCaseGen on the kernel engine (see the module's description)."""

    def __init__(self, cesmroot=None, tools=True, log_level="INFO", start=False,
                 **case_creator):
        """Create the GUI. It shows a Start button, or starts at once if start is True.

        Parameters
        ----------
        cesmroot : str, optional
            The CESM checkout. By default, the one CIME finds.
        tools : bool
            False to leave out the tools of the custom grids, and to let the case creator
            only show its commands, e.g., for a demo.
        log_level : str
            The least severe level the log keeps: DEBUG, INFO, WARNING or ERROR.
        start : bool
            True to start at once.
        case_creator : dict
            Parameters of the case creator, e.g., ninst=2 or add_grids_to_ccs_config=False
            (see tools.case_creator.CaseCreator).
        """
        from ProConPy.frontends.ipywidgets.adapter import Adapter
        _find_file_chooser()
        self.log = Log(LOGGERS, level=log_level, also=OTHER_LOGGERS)
        self.log.attach()
        self.controller = Controller(
            startup=Startup(startup_phases(cesmroot, tools, case_creator)), log=self.log,
            title="visualCaseGen", help_text=HELP, loop=_running_loop())
        self.adapter = Adapter(self.controller)
        if start:
            self.start()

    def start(self):
        """Run the startup phases, and return the outcome."""
        if self.controller.loop is None:
            self.controller.loop = _running_loop()
        return self.adapter.send(Intent.start())

    @property
    def session(self):
        """Return the session, or None before the start."""
        return self.controller.session

    def close(self):
        """Stop the tools, stop observing the session, remove the log's handler and close
        the widgets."""
        self.controller.close()
        self.log.detach()
        self.adapter.root.close()

    def _repr_mimebundle_(self, **kwargs):
        return self.adapter.root._repr_mimebundle_(**kwargs)
