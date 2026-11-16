"""The plan of a new CESM case, i.e., the commands and file edits that create and set up the
case of a configuration, in the order they run.

plan(config, cime) reads a configuration (see configuration) and the files that the tools of a
custom grid wrote, e.g., the depths of a new ocean grid's topography, and returns a Plan. It
changes no file. A Plan is a list of steps. A step consists of:
 - the lines it prints, e.g., the create_newcase command.
 - what it does when the plan is executed, e.g., run that command. Some steps only print, and
   some only act, e.g., removing the backups of the ccs_config files at the end.
show(plan, out) prints every step, i.e., what "Show Commands" shows. execute(plan, out) prints
each step and does it, in order. A plan that could not be completed keeps the error that
stopped it, and show and execute raise that error after the steps before it.

A custom grid is added to CIME's ccs_config files, i.e., a <model_grid> entry with the
component grids in modelgrid_aliases_nuopc.xml and, for a new ocean grid, a <domain> entry in
component_grids_nuopc.xml. execute keeps a backup of each file it changes, and
restore_ccs_config puts the backups back if the case creation fails. When ccs_config cannot be
written, the grids are set with xmlchange instead.

The functions that write the xmlchange commands and the user_nl changes are shared with the
case tools of the ConfigVar widgets (see custom_widget_types.case_tools).
"""

import math
import os
import shlex
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from xml.etree.ElementTree import SubElement

from visualCaseGen import custom_grid_layout as layout
from visualCaseGen.tools.clm_modifiers import is_transient, start_time

COMMENT = "\033[01;96m"  # bold, cyan
SUCCESS = "\033[1;32m"  # bold, green
ERROR = "\033[1;31m"  # bold, red
RESET = "\033[0m"
BPOINT = "•"

#: The ccs_config files that a custom grid is added to.
CCS_CONFIG_FILES = ("ccs_config/modelgrid_aliases_nuopc.xml",
                    "ccs_config/component_grids_nuopc.xml")


@dataclass(frozen=True)
class Step:
    """A step of a plan.

    It consists of:
     - lines: the lines that the step prints, each as one call of print.
     - run: what the step does when the plan is executed, a function of the output, or None.
    """

    lines: tuple = ()
    run: object = None


@dataclass(frozen=True)
class Plan:
    """The plan of a new case.

    It consists of:
     - steps: the steps, in order (see Step).
     - entries: the ccs_config entries that the plan adds, i.e., <model_grid> and <domain>
       elements.
     - error: the error that stopped a plan that could not be completed, or None.
    """

    steps: tuple
    entries: tuple = ()
    error: BaseException | None = None


def plan(config, cime, *, add_grids_to_ccs_config=True, allow_xml_override=False):
    """Return the plan of a new case for a configuration.

    Parameters
    ----------
    config : Mapping
        The configuration, by the names of the configuration variables (see configuration).
    cime : CIME_interface
        CIME's interface, for the paths, the machines and the grids.
    add_grids_to_ccs_config : bool
        If True, add a custom grid to the ccs_config files. Otherwise set its grids with
        xmlchange.
    allow_xml_override : bool
        If True, an entry of the ccs_config files with the name of the custom grid is replaced.
        Otherwise the plan stops with an error.
    """
    builder = _Builder(config, cime, add_grids_to_ccs_config, allow_xml_override)
    error = None
    try:
        builder.build()
    except Exception as exception:
        error = exception
    return Plan(tuple(builder.steps), tuple(builder.entries), error)


def show(case_plan, out=None):
    """Print the steps of a plan, i.e., the commands without running them.

    Raise the error of a plan that could not be completed, after the steps before it.

    Parameters
    ----------
    case_plan : Plan
        The plan.
    out : file or context manager, optional
        Where to print: a file-like object, or an output widget. By default, the standard
        output.
    """
    out = sys.stdout if out is None else out
    for step in case_plan.steps:
        _say(out, *step.lines)
    if case_plan.error is not None:
        raise case_plan.error


def execute(case_plan, out=None):
    """Print and run the steps of a plan, in order.

    Raise the error of the first step that fails, or of a plan that could not be completed.
    The ccs_config files are then left as the failed step left them (see restore_ccs_config).

    Parameters
    ----------
    case_plan : Plan
        The plan.
    out : file or context manager, optional
        Where to print: a file-like object, or an output widget. By default, the standard
        output.
    """
    out = sys.stdout if out is None else out
    for step in case_plan.steps:
        _say(out, *step.lines)
        if step.run is not None:
            step.run(out)
    if case_plan.error is not None:
        raise case_plan.error


def restore_ccs_config(cime):
    """Put back the backups of the ccs_config files that execute made, if any."""
    for name in CCS_CONFIG_FILES:
        backup = Path(cime.srcroot) / f"{name}.orig"
        if backup.exists():
            shutil.move(backup, Path(cime.srcroot) / name)


def remove_ccs_config_backups(cime):
    """Remove the backups of the ccs_config files that execute made, if any."""
    for name in CCS_CONFIG_FILES:
        backup = Path(cime.srcroot) / f"{name}.orig"
        if backup.exists():
            os.remove(backup)


def is_non_local(cime, machine):
    """Return True if the case is made for a machine other than the one that runs
    visualCaseGen."""
    return cime.machine is not None and cime.machine != machine


def cores_for_grid(num_points, min_points_per_core=32, max_points_per_core=300,
                   ideal_multiple_of_cores_used=128):
    """Return the number of ocean cores for a grid of num_points points.

    The number is the smallest that keeps at most max_points_per_core points per core. If
    more than ideal_multiple_of_cores_used cores could be used, i.e., with at least
    min_points_per_core points each, it is rounded up to a multiple of that number.
    """
    min_cores = math.ceil(num_points / max_points_per_core)
    max_cores = math.ceil(num_points / min_points_per_core)
    if max_cores < ideal_multiple_of_cores_used:
        return min_cores
    multiple = ideal_multiple_of_cores_used
    return ((min_cores + multiple - 1) // multiple) * multiple


def xmlchange_command(var, val, is_non_local=False):
    """Return the ./xmlchange command that sets a case variable, as a list of arguments."""
    cmd = ["./xmlchange", f"{var}={val}"]
    if is_non_local is True:
        cmd.append("--non-local")
    return cmd


def run_xmlchange_command(cmd, caseroot):
    """Run an ./xmlchange command in the case directory. Raise RuntimeError if it fails."""
    # Without a shell, a missing ./xmlchange raises OSError rather than
    # returning a nonzero code; report both the same way.
    try:
        runout = subprocess.run(cmd, capture_output=True, text=True, cwd=caseroot)
    except OSError as e:
        raise RuntimeError(f"Error running {shlex.join(cmd)} in {caseroot}: {e}") from e
    if runout.returncode != 0:
        raise RuntimeError(
            f"Error running {shlex.join(cmd)} in {caseroot}:\n{runout.stderr}"
        )


def user_nl_filenames(model, ninst):
    """Return the names of the user_nl files of a model: user_nl_<model> for a single
    instance, and user_nl_<model>_NNNN for each of several instances."""
    ninst = 1 if ninst is None else ninst
    if ninst == 1:
        return [f"user_nl_{model}"]
    return [f"user_nl_{model}_{str(i).zfill(4)}" for i in range(1, ninst + 1)]


def user_nl_lines(user_nl_filename, var_val_pairs, comment=None, log_title=True):
    """Return the lines printed for the changes to one user_nl file."""
    lines = []
    if log_title:
        lines.append(f"{COMMENT}Adding parameter changes to {user_nl_filename}:{RESET}\n")
    if comment:
        lines.append(f"  ! {comment}")
    for var, val in var_val_pairs:
        lines.append(f"  {var} = {val}")
    lines.append("")
    return lines


def write_user_nl(path, var_val_pairs, comment=None):
    """Append changes to a user_nl file."""
    with open(path, "a") as f:
        if comment:
            f.write(f"\n! {comment}\n")
        for var, val in var_val_pairs:
            f.write(f"{var} = {val}\n")


def _say(out, *lines):
    """Print lines to an output: a file-like object, or a context manager inside which print
    goes to the output, e.g., an output widget."""
    if hasattr(out, "write"):
        for line in lines:
            print(line, file=out)
        return
    with out:
        for line in lines:
            print(line)


class _Builder:
    """The steps of a plan as they are found, in order."""

    def __init__(self, config, cime, add_grids_to_ccs_config, allow_xml_override):
        self.config, self.cime = config, cime
        self.add_grids = add_grids_to_ccs_config
        self.allow_override = allow_xml_override
        self.steps, self.entries = [], []
        self.caseroot = self.resolution = None
        self.non_local = is_non_local(cime, config.get("MACHINE"))

    # Steps

    def say(self, *lines):
        """Add a step that only prints."""
        self.steps.append(Step(tuple(lines)))

    def xmlchange(self, var, val):
        """Add a step that sets a case variable with xmlchange."""
        cmd = xmlchange_command(var, val, self.non_local)
        caseroot = self.caseroot
        self.steps.append(Step((shlex.join(cmd),),
                               run=lambda out: run_xmlchange_command(cmd, caseroot)))

    def user_nl(self, model, var_val_pairs, comment=None, log_title=True):
        """Add a step per user_nl file of a model that appends changes to it."""
        assert isinstance(var_val_pairs, list)
        assert all(isinstance(pair, tuple) for pair in var_val_pairs)
        caseroot = self.caseroot
        for filename in user_nl_filenames(model, self.config.get("NINST")):
            self.steps.append(Step(
                tuple(user_nl_lines(filename, var_val_pairs, comment, log_title)),
                run=lambda out, path=Path(caseroot) / filename: write_user_nl(
                    path, var_val_pairs, comment)))

    def add_ccs_config_entry(self, name, label, message, tag, key, value, exists, children):
        """Add a step that prints a message, and a step that adds an entry to a ccs_config
        file and keeps a backup of the file. The entry is added to the plan's entries.

        Parameters
        ----------
        name : str
            The name of the file in ccs_config, e.g., modelgrid_aliases_nuopc.xml.
        label : str
            The name of the file in the message of a missing file.
        message : str
            What the first step prints.
        tag, key, value : str
            The entry's tag, and the attribute that names the entry with its value, e.g.,
            <model_grid alias="panama">.
        exists : str
            The error if the file has an entry of that name and it may not be replaced.
        children : sequence of (str, dict, str)
            The tag, the attributes and the text of each element in the entry.
        """
        ccs_config_root = Path(self.cime.srcroot) / "ccs_config"
        assert ccs_config_root.exists(), f"ccs_config_root {ccs_config_root} does not exist."
        path = ccs_config_root / name
        assert path.exists(), f"{label} {path} does not exist."
        if not os.access(path, os.W_OK):
            raise RuntimeError(f"Cannot write to {path}.")
        self.say(message)

        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        tree = ET.parse(path, parser=parser)
        root = tree.getroot()
        # An entry with the same name is replaced, if allowed
        for entry in root.findall(tag):
            if entry.attrib[key] == value:
                if self.allow_override:
                    root.remove(entry)
                else:
                    raise RuntimeError(exists)
        entry = SubElement(root, tag, attrib={key: value})
        for child_tag, attrib, text in children:
            SubElement(entry, child_tag, attrib=attrib).text = text
        self.entries.append(entry)

        def write(out):
            shutil.copy(path, ccs_config_root / f"{name}.orig")
            ET.indent(tree)
            tree.write(path, encoding="utf-8", xml_declaration=True)
        self.steps.append(Step(run=write))

    # The plan

    def build(self):
        """Add the steps of the plan."""
        config = self.config
        self.final_checks()
        mode = config["COMPSET_MODE"]
        if mode == "Standard":
            compset = config["COMPSET_ALIAS"]
        elif mode == "Custom":
            compset = config["COMPSET_LNAME"]
        else:
            raise RuntimeError(f"Unknown compset mode: {mode}")

        caseroot = Path(config["CASEROOT"])
        if not caseroot.is_absolute():
            caseroot = Path.home() / caseroot
        if not os.access(caseroot.parent.as_posix(), os.W_OK):
            raise RuntimeError(f"Cannot write to {caseroot}. Please choose another directory.")

        grid_mode = config["GRID_MODE"]
        if grid_mode == "Standard":
            resolution = config["GRID"]
        elif grid_mode == "Custom":
            if self.add_grids:
                resolution = Path(config["CUSTOM_GRID_PATH"]).name
            else:
                # The grids are set with xmlchange, after create_newcase
                resolution = "USER_RES"
        else:
            raise RuntimeError(f"Unknown grid mode: {grid_mode}")
        custom = grid_mode == "Custom"
        self.caseroot, self.resolution = caseroot, resolution

        self.say(f"{COMMENT}Creating case...{RESET}\n")
        if custom and self.add_grids:
            custom_grid_path, ocn_grid_mode, ocn_grid = self.custom_ocn_grid()
            self.update_modelgrid_aliases(custom_grid_path, ocn_grid)
            if ocn_grid_mode == "Create New":
                self.update_component_grids(ocn_grid)
        self.create_newcase(compset)
        if custom and not self.add_grids:
            _, ocn_grid_mode, ocn_grid = self.custom_ocn_grid()
            self.update_grids_via_xmlchange(ocn_grid, ocn_grid_mode)
        self.say(f"{COMMENT}Navigating to the case directory:{RESET}\n", f"cd {caseroot}\n")
        if custom:
            self.apply_lnd_grid_xmlchanges()
            self.apply_ocn_grid_xmlchanges()
            self.apply_runoff_ocn_mapping_xmlchanges()
        self.case_setup()
        self.copy_ww3_inputs()
        if custom:
            self.apply_mom_namelist_changes()
            self.apply_cice_namelist_changes()
            self.apply_clm_namelist_changes()
        if self.add_grids:
            self.steps.append(Step(run=lambda out: remove_ccs_config_backups(self.cime)))

    def final_checks(self):
        """Raise if the case cannot be created: no case directory, an existing one, no
        machine, or no project on a machine that needs one."""
        config = self.config
        caseroot = config["CASEROOT"]
        if caseroot is None:
            raise RuntimeError("No case directory and name specified yet.")
        if Path(caseroot).exists():
            raise RuntimeError(f"Case directory {caseroot} already exists.")
        elif config["MACHINE"] is None:
            raise RuntimeError("No machine specified yet.")
        elif (config.get("PROJECT") in [None, ""]
              and self.cime.project_required.get(config["MACHINE"], False) is True):
            raise RuntimeError("No project specified yet.")

    def custom_ocn_grid(self):
        """Return the path of the custom grid, the ocean grid mode and the ocean grid's name,
        and raise if they are not known."""
        config = self.config
        ocn_grid_mode = config["OCN_GRID_MODE"]
        lnd_grid_mode = config["LND_GRID_MODE"]
        custom_grid_path = Path(config["CUSTOM_GRID_PATH"])
        if not custom_grid_path.exists():
            if ocn_grid_mode != "Standard" or lnd_grid_mode != "Standard":
                raise RuntimeError(f"Custom grid path {custom_grid_path} does not exist.")
        if ocn_grid_mode == "Standard":
            ocn_grid = config["CUSTOM_OCN_GRID"]
        elif ocn_grid_mode in ["Modify Existing", "Create New"]:
            ocn_grid = config["CUSTOM_OCN_GRID_NAME"]
        else:
            raise RuntimeError(f"Unknown ocean grid mode: {ocn_grid_mode}")
        if ocn_grid is None:
            raise RuntimeError("No ocean grid specified.")
        return custom_grid_path, ocn_grid_mode, ocn_grid

    def update_modelgrid_aliases(self, custom_grid_path, ocn_grid):
        """Add the <model_grid> entry of the custom grid."""
        config = self.config
        resolution_name = custom_grid_path.name
        atm_grid = config["CUSTOM_ATM_GRID"]
        lnd_grid = config["CUSTOM_LND_GRID"]
        rof_grid = config["CUSTOM_ROF_GRID"]
        glc_grid = config.get("CUSTOM_GLC_GRID")
        if glc_grid in ("", "null"):
            glc_grid = None
        wav_grid = self.wav_grid(ocn_grid) if config["COMP_WAV"] != "swav" else None

        grids = [("atm", atm_grid), ("lnd", lnd_grid), ("ocnice", ocn_grid)]
        component_grids_str = f' atm grid: "{atm_grid}" \n'
        component_grids_str += f' lnd grid: "{lnd_grid}" \n'
        component_grids_str += f' ocn grid: "{ocn_grid}".\n'
        if rof_grid is not None and rof_grid != "":
            grids.append(("rof", rof_grid))
            component_grids_str += f' rof grid: "{rof_grid}".\n'
        if glc_grid is not None:
            grids.append(("glc", glc_grid))
            component_grids_str += f' glc grid: "{glc_grid}".\n'
        if wav_grid is not None:
            grids.append(("wav", wav_grid))
        self.add_ccs_config_entry(
            "modelgrid_aliases_nuopc.xml", "modelgrid_aliases_xml",
            f'{BPOINT} Updating ccs_config/modelgrid_aliases_nuopc.xml file to include the new '
            f'resolution "{resolution_name}" consisting of the following component grids.\n'
            f'{component_grids_str}',
            "model_grid", "alias", resolution_name,
            f"Resolution {resolution_name} already exists in modelgrid_aliases.",
            [("grid", {"name": name}, grid) for name, grid in grids])

    def new_ocn_mesh(self):
        """Return the ESMF mesh of the new ocean grid, which must exist."""
        grid_path, name, attempt_id = layout.new_grid(self.config)
        ocn_dir = layout.ocn_dir(grid_path)
        assert ocn_dir.exists(), f"Ocean grid directory {ocn_dir} does not exist."
        ocn_mesh = layout.esmf_mesh_file(grid_path, name, attempt_id)
        assert ocn_mesh.exists(), f"Ocean mesh file {ocn_mesh} does not exist."
        return ocn_mesh

    def update_component_grids(self, ocn_grid):
        """Add the <domain> entry of a new ocean grid."""
        config = self.config
        ocn_mesh = self.new_ocn_mesh()
        self.add_ccs_config_entry(
            "component_grids_nuopc.xml", "component_grids_xml",
            f'{BPOINT} Updating ccs_config/component_grids_nuopc.xml file to include '
            f'newly generated ocean grid "{ocn_grid}" with the following properties:\n'
            f' nx: {config["OCN_NX"]}, ny: {config["OCN_NY"]}.'
            f' ocean mesh: {ocn_mesh}.{RESET}\n',
            "domain", "name", ocn_grid,
            f"Ocean grid {ocn_grid} already exists in component_grids.",
            [("nx", {}, str(config["OCN_NX"])), ("ny", {}, str(config["OCN_NY"])),
             ("mesh", {}, ocn_mesh.as_posix()),
             ("desc", {}, f"New ocean grid {ocn_grid} generated by mom6_forge")])

    def create_newcase(self, compset):
        """Add the step that checks the machine, which only execute runs, and the
        create_newcase step."""
        config = self.config
        machine = config["MACHINE"]

        def check(out):
            if machine in [None, "CESM_NOT_PORTED"]:
                raise RuntimeError("CESM is not ported to the current machine. "
                                   "Therefore, case creation is disabled. "
                                   "You can instead click 'Show Commands' to see the necessary "
                                   "steps to create a case on a supported machine.")

        cmd = (
            f"{self.cime.cimeroot}/scripts/create_newcase "
            + f"--compset {compset} "
            + f"--res {self.resolution} "
            + f"--case {self.caseroot} "
            + f"--machine {machine} "
            + "--run-unsupported "
            + "--handle-preexisting-dirs a "
        )
        if pecount := config.get("PECOUNT"):
            cmd += f"--pecount {pecount} "
        if project := config.get("PROJECT"):
            cmd += f"--project {project} "
        ninst = 1 if config.get("NINST") is None else config["NINST"]
        if ninst != 1:
            cmd += f"--ninst {ninst} "
        if self.non_local:
            cmd += "--non-local "

        def run(out):
            runout = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                                    stdin=subprocess.DEVNULL)
            if runout.returncode == 0:
                _say(out, f"{COMMENT}The create_newcase command was successful.{RESET}\n")
            else:
                _say(out, f"{ERROR}Error creating case.{RESET}\n", f"{runout.stderr}\n")
            if runout.returncode != 0:
                if "Aborting by user request" in runout.stderr:
                    raise RuntimeError(
                        "Error creating case: a previous case with the same name left its "
                        "build/run directories behind (see the message above). Remove them, "
                        "or choose a different case name.")
                raise RuntimeError("Error creating case.")

        self.steps.append(Step(run=check))
        self.steps.append(Step(
            (f"{COMMENT}Running the create_newcase tool with the following command:{RESET}\n",
             f"{cmd}\n"),
            run=run))

    def case_setup(self):
        """Add the case.setup step."""
        cmd = "./case.setup"
        if self.non_local:
            cmd += " --non-local"
        caseroot = self.caseroot

        def run(out):
            runout = subprocess.run(cmd, shell=True, capture_output=True, cwd=caseroot)
            if runout.returncode != 0:
                raise RuntimeError(f"Error running {cmd}.")

        self.steps.append(Step(
            (f"{COMMENT}Running the case.setup script with the following command:{RESET}\n",
             f"{cmd}\n"),
            run=run))

    def modified_mask_mesh(self):
        """Return the mesh mask that the mesh mask modifier wrote, which must exist."""
        config = self.config
        path = layout.clm_tool_output(config["CUSTOM_GRID_PATH"], config["CUSTOM_LND_GRID"],
                                      "mesh_mask_modifier")
        assert path.exists(), f"Modified mask mesh file {path} does not exist."
        return path

    def modified_lnd_grid_xmlchanges(self):
        """Add the xmlchanges of a modified land grid: its mesh and the modified mask mesh.
        Nothing is added with MOM6, whose ocean grid gives the land mask."""
        config = self.config
        if config["COMP_OCN"] != "mom":
            self.say(f"{COMMENT}Apply custom land grid xml changes:{RESET}\n")
            self.xmlchange("LND_DOMAIN_MESH", config["INPUT_MASK_MESH"])
            self.xmlchange("MASK_MESH", self.modified_mask_mesh())

    def apply_lnd_grid_xmlchanges(self):
        """Add the xmlchanges of a modified land grid whose grids are added to ccs_config.
        Without ccs_config, update_grids_via_xmlchange has added them."""
        lnd_grid_mode = self.config["LND_GRID_MODE"]
        if not self.add_grids:
            return
        if lnd_grid_mode == "Modified":
            self.modified_lnd_grid_xmlchanges()
        else:
            assert lnd_grid_mode in [None, "", "Standard"], (
                f"Unknown land grid mode: {lnd_grid_mode}")

    def apply_ocn_grid_xmlchanges(self):
        """Add the xmlchange of the ocean cores for a new MOM6 grid, from its size."""
        config = self.config
        if config["COMP_OCN"] == "mom" and config["OCN_GRID_MODE"] == "Create New":
            num_points = int(config["OCN_NX"]) * int(config["OCN_NY"])
            self.say(f"{COMMENT}Apply NTASK grid xml changes:{RESET}\n")
            self.xmlchange("NTASKS_OCN", cores_for_grid(num_points))

    def apply_runoff_ocn_mapping_xmlchanges(self):
        """Add the xmlchanges of a new runoff to ocean map."""
        status = self.config.get("ROF_OCN_MAPPING_STATUS")
        if status is not None and status.startswith("CUSTOM:"):
            nn_map_file, nnsm_map_file = status[7:].split(",")
            self.say(f"{COMMENT}Apply runoff to ocean mapping xml changes:{RESET}\n")
            self.xmlchange("ROF2OCN_ICE_RMAPNAME", nnsm_map_file)
            self.xmlchange("ROF2OCN_LIQ_RMAPNAME", nnsm_map_file)

    def wav_uses_custom_ocn_grid(self):
        """Return True if the wave component uses the new ocean grid as its grid, i.e., there
        is a new ocean grid and the user did not pick a standard wave grid."""
        config = self.config
        if config["OCN_GRID_MODE"] != "Create New":
            return False
        wav_grid = config["CUSTOM_WAV_GRID"]
        picked_standard_wav_grid = (config["WAV_GRID_MODE"] == "Standard"
                                    and wav_grid not in (None, "", "null"))
        return not picked_standard_wav_grid

    def wav_grid(self, ocn_grid):
        """Return the wave grid of the custom grid: the ocean grid if the waves use the new
        ocean grid (see wav_uses_custom_ocn_grid), else the wave grid picked, or None."""
        if self.wav_uses_custom_ocn_grid():
            return ocn_grid
        wav_grid = self.config["CUSTOM_WAV_GRID"]
        return None if wav_grid in (None, "", "null") else wav_grid

    def copy_ww3_inputs(self):
        """Add the step that copies the WW3 input files of a new ocean grid to the run
        directory."""
        config = self.config
        custom_grid_path = config.get("CUSTOM_GRID_PATH")
        if not (config["COMP_WAV"] == "ww3" and custom_grid_path is not None
                and self.wav_uses_custom_ocn_grid()):
            return
        inp_files = list(Path(custom_grid_path).glob("wav/*.inp"))
        if not inp_files:
            return
        cime, caseroot, non_local = self.cime, self.caseroot, self.non_local

        def run(out):
            case = cime.get_case(caseroot.as_posix(), non_local=non_local)
            rundir = Path(case.get_value("RUNDIR"))
            if not os.access(rundir.as_posix(), os.W_OK):
                raise RuntimeError(
                    f"Cannot write to {rundir}. Please check permissions for the case "
                    f"directory.")
            ww3_moddef_dir = rundir / "ww3_moddef_create"
            ww3_moddef_dir.mkdir(parents=True, exist_ok=True)
            for inp_file in inp_files:
                shutil.copy(inp_file, ww3_moddef_dir / inp_file.name)

        self.steps.append(Step((f"{COMMENT}Copying WW3 input files to the case RUNDIR{RESET}\n",),
                               run=run))

    def update_grids_via_xmlchange(self, ocn_grid, ocn_grid_mode):
        """Add the xmlchanges of the grids of a new ocean grid and of a modified land grid,
        after create_newcase."""
        config, cime = self.config, self.cime
        if ocn_grid_mode == "Create New":
            ocn_mesh = self.new_ocn_mesh()
            self.say(
                f'{BPOINT} Updating case xml variables to include '
                f'newly generated ocean grid "{ocn_grid}" with the following properties:\n'
                f' nx: {config["OCN_NX"]}, ny: {config["OCN_NY"]}.'
                f' ocean mesh: {ocn_mesh}.{RESET}\n')
            # The ocean and the ice share the new ocean grid, and so do the waves unless a
            # standard wave grid was picked
            wav_uses_ocn_grid = self.wav_uses_custom_ocn_grid()
            for comp in ("OCN", "ICE", "WAV") if wav_uses_ocn_grid else ("OCN", "ICE"):
                self.xmlchange(f"{comp}_GRID", ocn_grid)
                self.xmlchange(f"{comp}_NX", config["OCN_NX"])
                self.xmlchange(f"{comp}_NY", config["OCN_NY"])
                self.xmlchange(f"{comp}_DOMAIN_MESH", ocn_mesh.as_posix())
            wav_grid = self.wav_grid(ocn_grid)
            if not wav_uses_ocn_grid and wav_grid is not None:
                self.xmlchange("WAV_GRID", wav_grid)
                self.xmlchange("WAV_DOMAIN_MESH", cime.get_mesh_path("wav", wav_grid))
            self.xmlchange("MASK_MESH", ocn_mesh.as_posix())
            self.xmlchange("ATM_GRID", config["CUSTOM_ATM_GRID"])
            self.xmlchange("LND_GRID", config["CUSTOM_LND_GRID"])
            self.xmlchange("ATM_DOMAIN_MESH", cime.get_mesh_path("atm", config["CUSTOM_ATM_GRID"]))
            self.xmlchange("LND_DOMAIN_MESH", cime.get_mesh_path("lnd", config["CUSTOM_LND_GRID"]))
            rof_grid = config["CUSTOM_ROF_GRID"]
            if rof_grid is not None and rof_grid != "" and rof_grid != "null":
                self.xmlchange("ROF_GRID", rof_grid)
                self.xmlchange("ROF_DOMAIN_MESH", cime.get_mesh_path("rof", rof_grid))
            glc_grid = config.get("CUSTOM_GLC_GRID")
            if glc_grid not in (None, "", "null"):
                self.xmlchange("GLC_GRID", glc_grid)

        lnd_grid_mode = config["LND_GRID_MODE"]
        if lnd_grid_mode == "Modified":
            self.modified_lnd_grid_xmlchanges()
        else:
            assert lnd_grid_mode in [None, "", "Standard"], (
                f"Unknown land grid mode: {lnd_grid_mode}")

    def apply_mom_namelist_changes(self):
        """Add the user_nl_mom changes of a new ocean grid."""
        import xarray as xr

        config = self.config
        ocn_grid_mode = config["OCN_GRID_MODE"]
        if ocn_grid_mode == "Standard":
            return
        elif ocn_grid_mode == "Modify Existing":
            raise NotImplementedError("Modify Existing Ocean Grid not yet implemented.")
        else:
            assert ocn_grid_mode == "Create New", f"Unknown ocean grid mode: {ocn_grid_mode}"

        grid_path, name, attempt_id = layout.new_grid(config)
        supergrid_file_path = layout.supergrid_file(grid_path, name, attempt_id)
        topo_file_path = layout.topo_file(grid_path, name, attempt_id)
        vgrid_file_path = layout.vgrid_file(grid_path, name, attempt_id)
        ocn_grid_path = layout.ocn_dir(grid_path)

        ds_topo = xr.open_dataset(topo_file_path)
        min_depth = ds_topo.attrs["min_depth"]
        max_depth = ds_topo.attrs["max_depth"]
        nk = len(xr.open_dataset(vgrid_file_path).dz)

        # Time steps from the grid resolution, with a coupling interval of 1800 s: a 1 degree
        # grid gets about 600 s. 1800 s is a multiple of dt, and dt is a power of 2 and/or 3.
        res_x = float(config["OCN_LENX"]) / int(config["OCN_NX"])
        res_y = float(config["OCN_LENY"]) / int(config["OCN_NY"])
        dt = 7200.0 * min(res_x, res_y)
        dt = min((1800.0 / n for n in [2**i * 3**j for i in range(10) for j in range(6)]
                  if 1800.0 % n == 0), key=lambda x: abs(dt - x))
        # dt_therm is dt times 4, 3 or 2, the first of which divides 1800 s
        dt_therm = (dt * 4 if 1800.0 % (dt * 4) == 0 else dt * 3 if 1800.0 % (dt * 3) == 0
                    else dt * 2 if 1800.0 % (dt * 2) == 0 else dt)

        self.user_nl(
            "mom",
            [
                ("INPUTDIR", ocn_grid_path),
                ("TRIPOLAR_N", "False"),
                ("REENTRANT_X", config["OCN_CYCLIC_X"]),
                ("REENTRANT_Y", "False"),
                ("NIGLOBAL", config["OCN_NX"]),
                ("NJGLOBAL", config["OCN_NY"]),
                ("GRID_CONFIG", "mosaic"),
                ("GRID_FILE", supergrid_file_path.name),
                ("TOPO_CONFIG", "file"),
                ("TOPO_FILE", topo_file_path.name),
                ("MAXIMUM_DEPTH", max_depth),
                ("MINIMUM_DEPTH", min_depth),
                ("NK", nk),
                ("COORD_CONFIG", "none"),
                ("ALE_COORDINATE_CONFIG", f"FILE:{vgrid_file_path.name}"),
                ("REGRIDDING_COORDINATE_MODE", "Z*"),
            ],
            comment="Custom Horizonal Grid, Topography, and Vertical Grid",
        )
        self.user_nl("mom", [("DT", str(dt)), ("DT_THERM", str(dt_therm))],
                     comment="Timesteps (based on grid resolution)", log_title=False)

        ic_mode = config["OCN_IC_MODE"]
        if ic_mode == "Simple":
            self.user_nl("mom", [("TS_CONFIG", "fit"), ("T_REF", config["T_REF"]),
                                 ("FIT_SALINITY", "True")],
                         comment="Simple Initial Conditions", log_title=False)
        elif ic_mode == "From File":
            init_file = Path(config["TEMP_SALT_Z_INIT_FILE"])
            # "TBD" is set by an application that handles the initial conditions itself
            if init_file.as_posix() != "TBD":
                def copy(out):
                    # The initial conditions file goes to INPUTDIR
                    if init_file.name not in [f.name for f in ocn_grid_path.glob("*.nc")]:
                        shutil.copy(init_file, ocn_grid_path / init_file.name)
                self.steps.append(Step(run=copy))
                self.user_nl(
                    "mom",
                    [
                        ("INIT_LAYERS_FROM_Z_FILE", "True"),
                        ("TEMP_SALT_Z_INIT_FILE", init_file.name),
                        ("Z_INIT_FILE_PTEMP_VAR", config["IC_PTEMP_NAME"]),
                        ("Z_INIT_FILE_SALT_VAR", config["IC_SALT_NAME"]),
                    ],
                    comment="Initial Conditions from File",
                    log_title=False,
                )
        else:
            raise RuntimeError(f"Unknown ocean initial conditions mode: {ic_mode}")

    def apply_cice_namelist_changes(self):
        """Add the user_nl_cice changes of a new ocean grid."""
        config = self.config
        if config["OCN_GRID_MODE"] == "Standard":
            return
        if not config["COMP_ICE"].startswith("cice"):
            return
        cice_grid_file_path = layout.cice_grid_file(*layout.new_grid(config))
        self.user_nl("cice", [("grid_format", '"nc"'),
                              ("grid_file", f'"{cice_grid_file_path}"'),
                              ("kmt_file", f'"{cice_grid_file_path}"')])

    def apply_clm_namelist_changes(self):
        """Add the user_nl_clm changes of a modified land grid."""
        config = self.config
        lnd_grid_mode = config["LND_GRID_MODE"]
        if lnd_grid_mode == "Standard":
            return
        assert lnd_grid_mode == "Modified", f"Unknown land grid mode: {lnd_grid_mode}"

        base_lnd_grid = config["CUSTOM_LND_GRID"]
        modified_fsurdat = layout.clm_tool_output(config["CUSTOM_GRID_PATH"], base_lnd_grid,
                                                  "fsurdat_modifier")
        assert modified_fsurdat.exists(), (
            f"Modified fsurdat file {modified_fsurdat} does not exist.")
        user_nl_clm_changes = [("fsurdat", f'"{modified_fsurdat}"')]

        # A transient run does not check the consistency of the dynamic PFTs. Its land use
        # time series file is not set: CLM expects other dimensions than its namelist gives.
        if is_transient(start_time(config)):
            flanduse_timeseries_path = self.cime.clm_flanduse[base_lnd_grid]
            assert flanduse_timeseries_path is not None, (
                f"Land use timeseries file for {base_lnd_grid} not found.")
            assert Path(flanduse_timeseries_path).exists(), (
                f"Land use timeseries file {flanduse_timeseries_path} does not exist.")
            user_nl_clm_changes.append(("check_dynpft_consistency", ".false."))
        self.user_nl("clm", user_nl_clm_changes)
