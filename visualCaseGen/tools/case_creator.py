"""The case creator as the tool of the launch stage: Show Commands prints the case's plan, and
Create Case runs it (see visualCaseGen.case_plan).

The tool holds the values of the case that no stage asks: the project, which a machine may
need, the number of instances and the PE layout size. It provides them to the configuration
under the names PROJECT, NINST and PECOUNT (see Tool.provides). A case created successfully
confirms the launch stage. A tool made for dry runs only, e.g., for a demo without CESM, offers
Show Commands alone.
"""

import re
import traceback

from ProConPy.frontends.screen import TEXT, Field
from ProConPy.frontends.tools import Tool, ToolResult
from visualCaseGen.case_plan import (COMMENT, RESET, SUCCESS, execute, plan, restore_ccs_config,
                                     show)

#: The configuration values that every action needs.
INPUTS = ("CASEROOT", "MACHINE")
#: Terminal colors, which the tool's output leaves out.
_COLORS = re.compile(r"\x1b\[[0-9;]*m|\x1b\[2K|\r")


class _Lines:
    """A file-like object that gives each line written to it to log, without colors."""

    def __init__(self, log):
        self._log, self._text = log, ""

    def write(self, text):
        self._text += _COLORS.sub("", text)
        *lines, self._text = self._text.split("\n")
        for line in lines:
            self._log(line)

    def flush(self):
        if self._text:
            self._log(self._text)
            self._text = ""


class CaseCreator(Tool):
    """The case creator of the launch stage."""

    def __init__(self, cime, ninst=1, pecount=None, add_grids_to_ccs_config=True,
                 allow_xml_override=False, dry_run_only=False):
        """Create the tool.

        Parameters
        ----------
        cime : CIME_interface
            CIME's interface.
        ninst : int
            The number of instances of each model.
        pecount : str or None
            The PE layout size for create_newcase, e.g., "M", or None for CIME's default.
        add_grids_to_ccs_config, allow_xml_override : bool
            See case_plan.plan.
        dry_run_only : bool
            True to offer Show Commands only.
        """
        actions, confirms = (("show", "Show Commands"),), ()
        if not dry_run_only:
            # A case created successfully confirms the launch stage
            actions, confirms = actions + (("create", "Create Case"),), ("create",)
        super().__init__("case_creator", "Case creator", INPUTS, actions,
                         cancellable=False, confirms=confirms)
        self.cime, self.ninst, self.pecount = cime, ninst, pecount
        self.add_grids, self.allow_override = add_grids_to_ccs_config, allow_xml_override
        #: The project of the case, or None.
        self.project = None

    def provides(self):
        """Return the values of the case that no stage asks, by their configuration names."""
        return {"PROJECT": self.project, "NINST": self.ninst, "PECOUNT": self.pecount}

    def needs_project(self, config):
        """Return True if the configuration's machine needs a project."""
        return self.cime.project_required.get(config.get("MACHINE"), False) is True

    def fields(self, config):
        """Return the project, on a machine that needs one."""
        if not self.needs_project(config):
            return ()
        return (Field(name="PROJECT", kind=TEXT, label="Project ID", text=self.project or "",
                      hint="The machine needs a project to charge the case to."),)

    def set_field(self, name, text):
        """Set the project."""
        if name != "PROJECT":
            return f"The case creator has no field {name!r}."
        self.project = text.strip() or None
        return None

    def missing(self, action, config):
        """Return the missing case directory and machine, and the project if needed."""
        missing = super().missing(action, config)
        if self.needs_project(config) and not self.project:
            missing.append("PROJECT")
        return missing

    def run(self, action, config, log, cancel):
        """Print the plan, or run it."""
        config = {**config, **self.provides()}
        case_plan = plan(config, self.cime, add_grids_to_ccs_config=self.add_grids,
                         allow_xml_override=self.allow_override)
        out = _Lines(log)
        try:
            if action == "show":
                show(case_plan, out)
                return ToolResult(True, "These are the commands that create the case.")
            execute(case_plan, out)
        except Exception as error:
            out.flush()
            if action == "create" and self.add_grids:
                restore_ccs_config(self.cime)
            # The traceback goes with the message, for an issue report
            return ToolResult(False, str(error), details=traceback.format_exc())
        out.write(f"{SUCCESS}Case created successfully at {config['CASEROOT']}.{RESET}\n\n"
                  f"{COMMENT}To further customize, build, and run the case, navigate to the "
                  f"case directory in your terminal.{RESET}\n")
        out.flush()
        return ToolResult(True, f"Case created successfully at {config['CASEROOT']}.")
