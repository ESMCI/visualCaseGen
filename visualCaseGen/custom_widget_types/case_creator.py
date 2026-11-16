from ProConPy.config_var import cvars
# ERROR is not used here: the case creator widget imports it from this module
from visualCaseGen.case_plan import (
    COMMENT, ERROR, RESET, SUCCESS, cores_for_grid, execute, is_non_local, plan,
    restore_ccs_config, show)
from visualCaseGen.custom_widget_types.cvars_config import CvarsConfig
from visualCaseGen.custom_widget_types.dummy_output import DummyOutput


class CaseCreator:
    """The case creator of the ConfigVars: it creates the case of the values in cvars by the
    case plan (see visualCaseGen.case_plan), and marks the case as created in
    CASE_CREATOR_STATUS."""

    def __init__(self, cime, output=None, allow_xml_override=False,
                 add_grids_to_ccs_config=True):
        """Initialize CaseCreator object.

        Parameters
        ----------
        cime : CIME
            The CIME instance.
        output : Output, optional
            The output widget to use for displaying log messages.
        allow_xml_override : bool, optional
            If True, allow overwriting existing entries in CESM xml files such as
            modelgrid_aliases_nuopc.xml and component_grids_nuopc.xml. If False, raise an
            error if an entry with the same name already exists.
        add_grids_to_ccs_config : bool, optional
            If True, a custom grid is added to the ccs_config xml files. Otherwise, e.g., when
            the user does not own the sandbox, its grids are set with xmlchange.
        """

        self._cime = cime
        self._out = DummyOutput() if output is None else output
        self._allow_xml_override = allow_xml_override
        self._add_grids_to_ccs_config = add_grids_to_ccs_config

    def revert_launch(self, do_exec=True):
        """This function is called when the case creation fails. It reverts the changes made
        to the ccs_config xml files."""
        if self._add_grids_to_ccs_config:
            restore_ccs_config(self._cime)

    def _is_non_local(self):
        """Check if the case is being created on a machine different from the one
        that runs visualCaseGen."""
        return is_non_local(self._cime, cvars["MACHINE"].value)

    def create_case(self, do_exec):
        """Create and configure the case by running the necessary tools.

        Parameters
        ----------
        do_exec : bool, optional
            If True, print and execute the commands. If False, only print them
        """

        self._out.clear_output()
        case_plan = plan(CvarsConfig(), self._cime,
                         add_grids_to_ccs_config=self._add_grids_to_ccs_config,
                         allow_xml_override=self._allow_xml_override)
        if not do_exec:
            show(case_plan, self._out)
            return
        execute(case_plan, self._out)
        cvars["CASE_CREATOR_STATUS"].value = "OK"
        with self._out:
            caseroot = cvars["CASEROOT"].value
            print(
                f"{SUCCESS}Case created successfully at {caseroot}.{RESET}\n\n"
                f"{COMMENT}To further customize, build, and run the case, "
                f"navigate to the case directory in your terminal. To create "
                f"another case, restart the notebook.{RESET}\n"
            )

    @staticmethod
    def _calc_cores_based_on_grid(num_points, min_points_per_core=32, max_points_per_core=300,
                                  ideal_multiple_of_cores_used=128):
        """Calculate the number of cores based on the grid size."""
        return cores_for_grid(num_points, min_points_per_core, max_points_per_core,
                              ideal_multiple_of_cores_used)
