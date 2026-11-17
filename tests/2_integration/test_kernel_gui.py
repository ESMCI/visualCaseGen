"""Tests for the GUI of visualCaseGen on the kernel engine, on the catalogs of CESMROOT: three
configuration scenarios run through the text adapter and through the widgets, as a user runs
them, with the same screen at the end; the tool stages, which wait for their confirm buttons;
and two sessions, the GUI's and a script's, in one process. An exception in a click handler
fails a test (see tests.frontend_model.raise_widget_errors).

A scenario is a list of lines. A line names an intent (see ProConPy.frontends.text), which is
accepted, or refused if the line starts with "!". A line that starts with "=" checks the state:
"= stage S" the active stage, "= title T" its title, "= value V X" the text of a value,
"= config V X" a value of the configuration that the tools read, "= lname L" the compset long
name.
"""

import dataclasses
import logging
import time

import pytest

from ProConPy.frontends.controller import ACCEPTED, NONE, REFUSED
from ProConPy.frontends.ipywidgets.adapter import Adapter
from ProConPy.frontends.screen import StatusLine
from ProConPy.frontends.text import parse, render
from ProConPy.kernel.engine import Engine
from ProConPy.kernel.session import Session
from tests.frontend_model import classes, widgets_in
from visualCaseGen import custom_grid_layout as layout
from visualCaseGen import derived
from visualCaseGen.specs.cime_catalog import CLASSES
from visualCaseGen.tools.mom6_forge import required_files

pytestmark = pytest.mark.usefixtures("widget_errors_raise")

#: Pick each compset filter.
FILTERS = tuple(f"pick COMP_{c}_FILTER any" for c in CLASSES)

#: A custom compset, then a change of mind about its components.
CUSTOM_COMPSET = (
    "= stage ComponentSet", "pick COMPSET_MODE Custom", "= stage TimePeriod",
    "pick INITTIME 2000", "= stage Components",
    "pick COMP_ATM datm", "pick COMP_LND slnd", "pick COMP_ICE cice",
    "!pick COMP_LND clm", "= value COMP_LND slnd",
    "pick COMP_OCN mom", "pick COMP_ROF srof", "pick COMP_GLC sglc", "pick COMP_WAV ww3",
    # The physics are implied, so their stage closes by itself, and shows them until Continue
    "= stage ComponentOptions", "button ComponentPhysics continue",
    "toggle COMP_ATM_OPTION JRA", "apply COMP_ATM_OPTION",
    "toggle COMP_OCN_OPTION (none)", "apply COMP_OCN_OPTION",
    "toggle COMP_ICE_OPTION (none)", "apply COMP_ICE_OPTION",
    "button ComponentOptions continue",
    "= lname 2000_DATM%JRA_SLND_CICE_MOM6_SROF_SGLC_WW3",
    "= stage Grid", "pick GRID_MODE Standard", "= stage StandardGrid",
    # A change of mind: back to the components, which are shown, and then cleared
    "button Components reopen", "= stage StandardGrid", "button Components revert",
    "button Components change_confirmed", "= stage Components",
    "pick COMP_ATM cam", "!pick COMP_LND cam", "pick COMP_LND clm", "pick COMP_ROF mosart",
    "!pick COMP_ROF drof", "pick COMP_ROF mosart", "!pick COMP_LND slim",
    "= value COMP_LND clm",
    "pick COMP_OCN docn", "pick COMP_ICE cice", "pick COMP_GLC sglc", "pick COMP_WAV dwav",
    "= stage ComponentPhysics", "pick COMP_ATM_PHYS CAM60", "pick COMP_LND_PHYS CLM50",
    "= stage ComponentOptions", "button ComponentPhysics continue",
    "toggle COMP_ATM_OPTION (none)", "apply COMP_ATM_OPTION",
    "toggle COMP_LND_OPTION (none)", "!apply COMP_LND_OPTION",
    "toggle COMP_LND_OPTION (none)", "toggle COMP_LND_OPTION SP", "apply COMP_LND_OPTION",
    "toggle COMP_ICE_OPTION PRES", "apply COMP_ICE_OPTION",
    "toggle COMP_OCN_OPTION DOM", "apply COMP_OCN_OPTION",
    "toggle COMP_WAV_OPTION (none)", "!apply COMP_WAV_OPTION",
    "toggle COMP_WAV_OPTION (none)", "toggle COMP_WAV_OPTION CLIMO", "apply COMP_WAV_OPTION",
    "toggle COMP_ROF_OPTION FLOOD", "apply COMP_ROF_OPTION", "button ComponentOptions continue",
    "= lname 2000_CAM60_CLM50%SP_CICE%PRES_DOCN%DOM_MOSART%FLOOD_SGLC_DWAV%CLIMO",
    "= stage Grid", "pick GRID_MODE Standard", "= stage StandardGrid",
)

#: A standard compset, then a look back that changes nothing, and two changes of mind about
#: the support level.
STANDARD_COMPSET = (
    "pick COMPSET_MODE Standard", "= stage SupportLevel", "pick SUPPORT_LEVEL All",
    *FILTERS, "search COMPSET_ALIAS B1850C_LTso", "pick COMPSET_ALIAS B1850C_LTso",
    "pick GRID_MODE Standard",
    "button SupportLevel reopen", "= stage StandardGrid", "pick SUPPORT_LEVEL Supported",
    "button SupportLevel cancel", "= value SUPPORT_LEVEL All", "button StandardGrid reopen",
    "button SupportLevel reopen", "pick SUPPORT_LEVEL Supported",
    "button SupportLevel change_confirmed", "= title Supported compsets",
    "search COMPSET_ALIAS F2000climo", "pick COMPSET_ALIAS F2000climo",
    "= lname 2000_CAM60_CLM50%SP_CICE%PRES_DOCN%DOM_MOSART_SGLC_SWAV",
    "pick GRID_MODE Standard",
    "button SupportLevel reopen", "pick SUPPORT_LEVEL All",
    "button SupportLevel change_confirmed", "pick COMP_ATM_FILTER cam", "pick COMP_LND_FILTER clm",
    "button ModelsToInclude apply_defaults", "= stage StandardCompset",
    "button ModelsToInclude continue",
    "search COMPSET_ALIAS FW1850", "pick COMPSET_ALIAS FW1850",
    "pick GRID_MODE Standard", "= stage StandardGrid",
)

#: A standard compset with a custom grid, then a standard grid instead.
CUSTOM_GRID_TO_STANDARD = (
    "pick COMPSET_MODE Standard", "pick SUPPORT_LEVEL Supported",
    "search COMPSET_ALIAS F2000climo", "pick COMPSET_ALIAS F2000climo",
    "= value COMP_ATM_PHYS CAM60", "= value COMP_LND_PHYS CLM50", "= value COMP_ICE_PHYS CICE",
    "= value COMP_OCN_PHYS DOCN", "= value COMP_ROF_PHYS MOSART", "= value COMP_GLC_PHYS SGLC",
    "= value COMP_WAV_PHYS SWAV", "= config COMP_LND_OPTION SP",
    "= config COMP_ICE_OPTION PRES", "= config COMP_OCN_OPTION DOM",
    "= lname 2000_CAM60_CLM50%SP_CICE%PRES_DOCN%DOM_MOSART_SGLC_SWAV",
    "pick GRID_MODE Custom", "= stage CustomGridPath",
    # Nothing after the grid has a choice yet, so the grid reopens at once
    "button Grid reopen", "= stage Grid", "pick GRID_MODE Standard", "= stage StandardGrid",
)

SCENARIOS = {"custom compset": CUSTOM_COMPSET, "standard compset": STANDARD_COMPSET,
             "custom grid to standard": CUSTOM_GRID_TO_STANDARD}


def check(controller, line):
    """Check a line that starts with "=" against the controller's state."""
    session = controller.session
    word, name, *rest = line[2:].split(" ", 2)
    expected = " ".join([name] + rest) if word in ("stage", "title", "lname") else rest[0]
    if word == "stage":
        actual = session.active
    elif word == "title":
        actual = controller.presentation.stage_text(session, session.active)[0]
    elif word == "lname":
        actual = derived.compset_long_name(session, controller.presentation.catalog)
    elif word == "value":
        actual = session.views[name].codec.render(session.configuration.get(name))
    else:
        actual = controller.config[name]
    assert actual == expected, (line, actual)


def run_text(controller, lines):
    """Run a scenario through the controller, as the text adapter sends it."""
    for line in lines:
        if line.startswith("="):
            check(controller, line)
            continue
        refused = line.startswith("!")
        _, outcome = controller.handle(parse(line.lstrip("!")))
        expected = (REFUSED,) if refused else (ACCEPTED, NONE)
        assert outcome.kind in expected, (line, outcome)


def has_dropdown(adapter, name):
    """Return True if a variable is shown as a dropdown."""
    try:
        adapter.control("pick", name)
    except KeyError:
        return False
    return True


def show_group(adapter, name):
    """Show the fields of a variable's group next to its stage's diagram, as a user does by a
    click on the group's node, if the stage has a diagram."""
    for card in adapter.controller.screen().cards:
        field = next((f for f in card.fields if f.name == name), None)
        if field is not None and field.group and card.diagram is not None:
            adapter.control("show group", card.stage, field.group).click()


def show_unavailable(adapter, intent):
    """Show the unavailable options of a long list when the option of an intent is not shown,
    as a user who wants it does."""
    try:
        adapter.control(intent.kind, intent.name, intent.text)
    except KeyError:
        try:
            button = adapter.control("unavailable", intent.name)
        except KeyError:
            return
        if button.description.startswith("Show"):
            button.click()


def run_widgets(adapter, lines):
    """Run a scenario through the widgets, as a user does (see act_on_widgets), and check
    after each action that the screen shows no closed widget and exactly one open card."""
    for line in lines:
        if line.startswith("="):
            check(adapter.controller, line)
            continue
        act_on_widgets(adapter, line)
        closed = [type(x).__name__ for x in widgets_in(adapter.root) if x.comm is None]
        assert not closed, (line, closed)
        cards = [x for x in widgets_in(adapter.root) if "pcp-card-active" in classes(x)]
        assert len(cards) == 1, (line, len(cards))


def act_on_widgets(adapter, line):
    """Do a line of a scenario through the widgets, as a user does: a click on a button, a
    choice in a dropdown, a tick of a box, a value entered into a field; an option of a long
    list that is not shown is shown first with "Show unavailable", and the fields of a group
    in a diagram with a click on the group's node. A refused line may name an option that has
    no button or is not listed, or an Apply button that is disabled."""
    refused = line.startswith("!")
    intent = parse(line.lstrip("!"))
    if intent.kind in ("pick", "toggle", "apply", "set"):
        show_group(adapter, intent.name)
    if intent.kind in ("pick", "toggle"):
        show_unavailable(adapter, intent)
    try:
        if intent.kind == "pick" and has_dropdown(adapter, intent.name):
            dropdown = adapter.control("pick", intent.name)
            if intent.text not in dropdown.options:
                assert refused, f"{line}: not listed"
                return
            dropdown.value = intent.text
        elif intent.kind == "pick":
            adapter.control("pick", intent.name, intent.text).click()
        elif intent.kind == "toggle":
            box = adapter.control("toggle", intent.name, intent.text)
            box.value = not box.value
        elif intent.kind == "apply":
            button = adapter.control("apply", intent.name)
            if button.disabled:
                assert refused, line
                return
            button.click()
        elif intent.kind == "search":
            adapter.control("search", intent.name).value = intent.text
        elif intent.kind == "button":
            adapter.control("button", intent.stage, intent.name).click()
        elif intent.kind == "set":
            adapter.control("set", intent.name).value = intent.text
        else:
            raise AssertionError(f"no widget for {line}")
    except KeyError:
        assert refused, f"no widget for {line}"
        return
    expected = (REFUSED,) if refused else (ACCEPTED, NONE)
    assert adapter.outcome.kind in expected, (line, adapter.outcome)


@pytest.mark.parametrize("name", SCENARIOS)
def test_a_scenario_through_text_and_widgets(cesm, name):
    """A scenario gives the same screen through the text adapter and through the widgets,
    except for the status line's latest message: a refused Apply that the text adapter sends
    is a disabled button for a widget user."""
    text = cesm.controller()
    run_text(text, SCENARIOS[name])
    widgets = Adapter(cesm.controller())
    run_widgets(widgets, SCENARIOS[name])
    expected = dataclasses.replace(text.screen(), status_line=StatusLine())
    actual = dataclasses.replace(widgets.controller.screen(), status_line=StatusLine())
    assert actual == expected, "\n".join(render(text.screen()))


def test_repeating_a_scenario_takes_no_longer(cesm):
    """The custom compset scenario, three times, each after a revert to the first stage, takes
    no more than twice its shortest time."""
    controller = cesm.controller()
    shortest = None
    for _ in range(3):
        start = time.perf_counter()
        run_text(controller, CUSTOM_COMPSET)
        elapsed = time.perf_counter() - start
        assert shortest is None or elapsed < 2.0 * shortest, (elapsed, shortest)
        shortest = elapsed if shortest is None else min(shortest, elapsed)
        run_text(controller, ("button ComponentSet revert", "= stage ComponentSet"))


def test_the_compset_diagram_and_its_presets_come_from_the_catalog(cesm):
    """The stages of a custom compset show a diagram with one node per class, whose models
    are named only if they are models of CIME's catalog. A preset of the components picks the
    models of its compset, and the card stays open, asking the user to continue. The presets
    are offered again once the stage is cleared."""
    from visualCaseGen.presentation import MODEL_NAMES
    models = {m for c in cesm.catalog.models.values() for m in c}
    assert set(MODEL_NAMES) <= models
    controller = cesm.controller(tools=False)
    run_text(controller, ("pick COMPSET_MODE Custom", "pick INITTIME 2000"))
    card = next(c for c in controller.screen().cards if c.focus)
    # The nodes are in the order of the compset long name
    assert [n.group for n in card.diagram.nodes] == list(CLASSES)
    assert not any(n.value for n in card.diagram.nodes) and card.presets
    compsets = {s.alias: s for s in cesm.catalog.compsets}
    for preset in card.presets:
        run_text(controller, (f"preset Components {preset.name}",))
        components = compsets[preset.name].components
        assert all(controller.session.configuration[f"COMP_{c}"] == components[c][0]
                   for c in CLASSES), preset.name
        card = next(c for c in controller.screen().cards if c.focus)
        assert card.stage == "Components", preset.name
        assert card.prompt.text.startswith(f"Started from {preset.label}."), card.prompt.text
        assert [b.name for b in card.prompt.buttons] == ["continue"]
        run_text(controller, ("button Components reopen", "button Components revert"))
        if controller.session.active != "Components":
            # The question that asks before clearing the later stages
            run_text(controller, ("button Components change_confirmed",))
        assert next(c for c in controller.screen().cards if c.focus).presets


def test_the_options_list_hides_no_option_the_spec_allows(cesm):
    """The options of a physics that the spec allows, e.g., DLND's LCPL, which only compsets
    use, are never hidden from its options list. The allowed options come from the spec's
    option tables, so the test does not repeat the catalog lists that hidden uses."""
    from types import SimpleNamespace

    from visualCaseGen.presentation import CesmPresentation
    presentation = CesmPresentation(cesm.catalog)
    for c in CLASSES:
        prefix, allowed = f"{c} option ", {}
        for table in cesm.spec.tables:
            if table.name.startswith(prefix):
                for (physics,) in table.rows:
                    allowed.setdefault(physics, set()).add(table.name[len(prefix):])
        for model in cesm.catalog.models[c]:
            for physics in cesm.catalog.physics[model]:
                session = SimpleNamespace(spec=cesm.spec, configuration={
                    f"COMP_{c}": model, f"COMP_{c}_PHYS": physics})
                hidden = presentation.hidden(session, f"COMP_{c}_OPTION")
                assert not hidden & allowed.get(physics, set()), (physics, hidden)


def prompt(controller, stage):
    """Return the question of a stage's card."""
    return next(c for c in controller.screen().cards if c.stage == stage).prompt


def test_a_new_ocean_grid_waits_for_the_notebooks_files(cesm, tmp_path, monkeypatch):
    """A number that the constraints refuse leaves its field at the value, with the reason.
    The new ocean grid's stage asks for its confirmation below its panel, with what is left:
    mom6_forge until its notebook wrote the grid's files. Confirm stays enabled and checks
    again when clicked, so it confirms once the notebook wrote the files, though the screen
    was drawn before."""
    monkeypatch.chdir(tmp_path)
    controller = cesm.controller()
    adapter = Adapter(controller)
    grid = tmp_path / "panama"
    run_text(controller, (
        "pick COMPSET_MODE Standard", "pick SUPPORT_LEVEL All", *FILTERS,
        "search COMPSET_ALIAS G_JRA", "pick COMPSET_ALIAS G_JRA", "pick GRID_MODE Custom",
        f"set CUSTOM_GRID_PATH {grid}", "= stage OceanGridMode",
        "pick OCN_GRID_MODE 'Create New'", "= stage NewOceanGrid",
        "pick OCN_GRID_EXTENT Global", "pick OCN_CYCLIC_X True", "set OCN_NX 60",
        "set OCN_NY 30", "set OCN_LENX 360", "set OCN_LENY 160"))
    adapter.render(controller.screen())
    adapter.control("set", "OCN_NX").value = "1"
    assert adapter.outcome.kind == REFUSED and "OCN_NX cannot be 1" in adapter.outcome.message
    assert adapter.control("set", "OCN_NX").value == "60"
    adapter.control("set", "OCN_NX").value = "sixty"
    assert adapter.control("set", "OCN_NX").value == "60"
    assert controller.session.configuration["OCN_NX"] == 60
    adapter.control("set", "CUSTOM_OCN_GRID_NAME").value = "panama_ocn"
    assert adapter.outcome.kind == ACCEPTED

    confirm = adapter.control("button", "NewOceanGrid", "confirm")
    assert not confirm.disabled
    assert "Run mom6_forge first" in prompt(controller, "NewOceanGrid").text
    adapter.control("run", "NewOceanGrid", "launch").click()
    adapter.render(controller.wait_for_tool("NewOceanGrid", timeout=60))
    tool = controller.tools["NewOceanGrid"]
    notebook = layout.notebook_file("panama_ocn", tool.attempt_id)
    assert notebook.exists() and adapter.opened == [str(notebook)]
    assert "ocean_hgrid_panama_ocn" in prompt(controller, "NewOceanGrid").text
    adapter.control("button", "NewOceanGrid", "confirm").click()
    assert adapter.outcome.kind == REFUSED
    # The notebook's cells would write these files, while the GUI shows the screen above
    config = {**controller.config, "MB_ATTEMPT_ID": tool.attempt_id}
    for path in required_files(config):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    adapter.control("button", "NewOceanGrid", "confirm").click()
    assert adapter.outcome.kind == ACCEPTED and controller.session.active != "NewOceanGrid"
    assert controller.config["MB_ATTEMPT_ID"] == tool.attempt_id


def test_the_runoff_map_and_show_commands(cesm, tmp_path, monkeypatch):
    """The runoff map's stage, after the implied runoff grid is shown, asks for its
    confirmation once a map is chosen. Its smoothing fields appear once the user chooses a
    new map, and take values; the user can also go on without a map. Show Commands prints
    the plan of the case without creating it."""
    monkeypatch.chdir(tmp_path)
    controller = cesm.controller()
    adapter = Adapter(controller)
    run_text(controller, (
        "pick COMPSET_MODE Standard", "pick SUPPORT_LEVEL All", *FILTERS,
        "search COMPSET_ALIAS C_JRA", "pick COMPSET_ALIAS C_JRA", "pick GRID_MODE Custom",
        f"set CUSTOM_GRID_PATH {tmp_path / 'tx'}", "pick OCN_GRID_MODE Standard",
        "search OCN_GRID tx2_3v2", "pick OCN_GRID tx2_3v2",
        "= stage RunoffToOceanMapping"))
    # The runoff grid is implied: its card shows it until Continue
    screen = controller.screen()
    assert [c.stage for c in screen.cards if c.focus] == ["RunoffGrid"]
    assert "Runoff grid = JRA025" in next(c for c in screen.cards if c.focus).prompt.text
    run_text(controller, ("button RunoffGrid continue",))
    adapter.render(controller.screen())
    assert prompt(controller, "RunoffToOceanMapping").text == \
        "Use the standard map, generate a new one, or continue without a map. Then confirm."
    # First a choice; the smoothing fields and the generator come with a new map
    with pytest.raises(KeyError):
        adapter.control("set", "ROF_OCN_MAPPING_RMAX")
    with pytest.raises(KeyError):
        adapter.control("run", "RunoffToOceanMapping", "generate")
    adapter.control("run", "RunoffToOceanMapping", "new").click()
    adapter.render(controller.wait_for_tool("RunoffToOceanMapping", timeout=120))
    rmax = adapter.control("set", "ROF_OCN_MAPPING_RMAX")
    assert rmax.value != "" and adapter.control("run", "RunoffToOceanMapping", "generate")
    rmax.value = "250"
    assert adapter.outcome.kind == ACCEPTED
    assert controller.tools["RunoffToOceanMapping"].smoothing["ROF_OCN_MAPPING_RMAX"] == 250.0
    # Without a map, e.g., for a new ocean grid with no coast yet, the stage can be confirmed
    adapter.control("run", "RunoffToOceanMapping", "skip").click()
    adapter.render(controller.wait_for_tool("RunoffToOceanMapping", timeout=60))
    assert prompt(controller, "RunoffToOceanMapping").text == "Confirm to go on."
    assert controller.tools["RunoffToOceanMapping"].status == "skip"
    adapter.control("run", "RunoffToOceanMapping", "standard").click()
    adapter.render(controller.wait_for_tool("RunoffToOceanMapping", timeout=60))
    adapter.control("button", "RunoffToOceanMapping", "confirm").click()
    assert adapter.outcome.kind == ACCEPTED
    assert controller.config["ROF_OCN_MAPPING_STATUS"] == "Standard"
    assert controller.session.active == "Launch"

    # Show Commands at the launch: the machine is set by the stage's defaults
    run_text(controller, (f"set CASEROOT {tmp_path / 'case'}",))
    if controller.tools["Launch"].needs_project(controller.config):
        run_text(controller, ("set PROJECT 12345",))
    adapter.render(controller.screen())
    assert [b.name for b in controller.screen().cards[-1].buttons].count("confirm") == 0
    adapter.control("run", "Launch", "show").click()
    panel = controller.wait_for_tool("Launch", timeout=60).cards[-1].tool
    assert panel.result_ok and any("create_newcase" in line for line in panel.log)
    assert controller.session.active == "Launch"


def test_the_file_explorer_comes_from_the_checkout_if_not_installed(monkeypatch):
    """Without ipyfilechooser in the environment, the GUI imports the copy in the
    repository's external folder."""
    from visualCaseGen import kernel_gui
    monkeypatch.setattr(kernel_gui.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(kernel_gui.sys, "path", list(kernel_gui.sys.path))
    kernel_gui._find_file_chooser()
    assert kernel_gui.sys.path[-1].endswith("external/ipyfilechooser")


def test_the_guis_session_and_a_scripts_session(cesm):
    """The GUI's session and a script's session coexist: each has its own z3 context, values
    and observers, so a change in one neither changes the other nor calls its observers."""
    gui = Adapter(cesm.controller())
    script = Session(cesm.spec, Engine(cesm.spec))
    calls = []
    script.observe(lambda session: calls.append("script"))
    assert gui.controller.session.engine.ctx is not script.engine.ctx
    gui.control("pick", "COMPSET_MODE", "Custom").click()
    assert gui.controller.session.configuration["COMPSET_MODE"] == "Custom"
    assert "COMPSET_MODE" not in script.configuration and calls == []
    assert script.assign("COMPSET_MODE", "Standard")
    assert calls == ["script"]
    assert gui.controller.session.configuration["COMPSET_MODE"] == "Custom"
    assert gui.controller.session.active == "TimePeriod" and script.active == "SupportLevel"
    shown = gui.controller.screen()
    assert [c.summary for c in shown.cards if c.state == "closed"] == ["Custom"]


def test_the_gui_starts_in_phases_and_leaves_the_root_logger_alone():
    """GUI(engine="kernel") shows its startup phases with their times, reaches the first stage,
    keeps the records of its loggers while open, the CIME interface's among them, and leaves
    the root logger's handlers and level as they were once closed. A second GUI, e.g., after a
    notebook cell ran again, keeps its records after the first one closes, and the loggers are
    as they were once both are closed."""
    from visualCaseGen import GUI
    from visualCaseGen.cime_interface import logger as cime_interface_logger
    root = logging.getLogger()
    before = (list(root.handlers), root.level)
    loggers = [logging.getLogger(n) for n in ("ProConPy", "visualCaseGen", "CIME",
                                              cime_interface_logger.name)]
    states = [(lg.level, lg.propagate) for lg in loggers]
    gui = GUI(engine="kernel")
    assert gui.controller.screen().phase == "welcome"
    outcome = gui.start()
    screen = gui.controller.screen()
    assert outcome.kind == ACCEPTED and screen.phase == "ready"
    assert [p.name for p in screen.startup.phases] == [
        "CIME interface", "catalog", "spec", "encoding", "startup checks", "first screen"]
    assert all(p.state == "done" and p.seconds is not None for p in screen.startup.phases)
    assert gui.session.active == "ComponentSet"
    logging.getLogger("visualCaseGen.example").warning("kept by the GUI's log")
    cime_interface_logger.warning("a warning of the CIME interface")
    assert "kept by the GUI's log" in gui.log.text()
    assert "a warning of the CIME interface" in gui.log.text()
    second = GUI(engine="kernel")
    gui.close()
    logging.getLogger("visualCaseGen.example").warning("kept by the second GUI's log")
    assert "kept by the second GUI's log" in second.log.text()
    second.close()
    assert (list(root.handlers), root.level) == before
    assert [(lg.level, lg.propagate) for lg in loggers] == states


def test_the_name_gui_stays_the_gui_after_the_module_gui_is_imported():
    """`from visualCaseGen import gui` gives the default GUI, built on first use, even after
    the module of the ConfigVar GUI, visualCaseGen/gui.py, was imported. Run in a new process,
    with GUI replaced, so that no GUI is built."""
    import subprocess
    import sys
    code = ("import sys, visualCaseGen\n"
            "visualCaseGen.GUI = lambda **kwargs: 'the GUI'\n"
            "import visualCaseGen.gui\n"
            "from visualCaseGen import gui\n"
            "assert gui == 'the GUI', gui\n"
            "assert type(sys.modules['visualCaseGen.gui']).__name__ == 'module'\n"
            "from visualCaseGen.gui import GUI\n"
            "assert GUI.__module__ == 'visualCaseGen.gui'\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                            timeout=300)
    assert result.returncode == 0, result.stderr[-2000:]
