"""The runoff to ocean map of a custom grid with MOM6: a standard map, if CESM has one for the
runoff grid and a standard ocean grid, or a new map made by mom6_forge's mapping module.

The user chooses first: the standard map, a new map, which shows the smoothing fields, filled
with suggested values, and the action that generates it, or no map, e.g., when the new ocean
grid has no coast yet. The map is kept as a status, as the case creator reads it: "Standard"
for the standard map, "CUSTOM:<nearest neighbor map>,<smoothed map>" for a new map, and
"skip" for no map. A new map is smoothed with a radius (RMAX) and an e-folding distance
(FOLD), in km. Without a map, the case keeps CIME's map names, so the user sets
ROF2OCN_LIQ_RMAPNAME and ROF2OCN_ICE_RMAPNAME before running it.
"""

import os

from ProConPy.frontends.screen import NUMBER, Field
from ProConPy.frontends.tools import FunctionFailed, Tool, ToolResult, run_function
from visualCaseGen import custom_grid_layout as layout

#: The configuration values that the tool reads.
INPUTS = ("CUSTOM_GRID_PATH", "OCN_GRID_MODE", "CUSTOM_ROF_GRID", "CUSTOM_OCN_GRID",
          "CUSTOM_OCN_GRID_NAME")


def standard_map_exists(config, cime):
    """Return True if CESM has a map from the runoff grid to a standard ocean grid."""
    if config["OCN_GRID_MODE"] != "Standard":
        return False
    return config["CUSTOM_OCN_GRID"] in cime.maps[config["CUSTOM_ROF_GRID"]]


def rof_grid_and_mesh(config, cime):
    """Return the runoff grid and its mesh file."""
    rof_grid = config["CUSTOM_ROF_GRID"]
    return rof_grid, cime.get_mesh_path("rof", rof_grid)


def ocn_grid_and_mesh(config, cime):
    """Return the ocean grid and its mesh file: a standard grid's, or the new grid's."""
    match config["OCN_GRID_MODE"]:
        case "Standard":
            ocn_grid = config["CUSTOM_OCN_GRID"]
            return ocn_grid, cime.get_mesh_path("ocnice", ocn_grid)
        case "Create New":
            grid_path, ocn_grid, attempt_id = layout.new_grid(config)
            return ocn_grid, layout.esmf_mesh_file(grid_path, ocn_grid, attempt_id)
        case mode:
            raise AssertionError(f"Unsupported OCN_GRID_MODE: {mode}")


def suggested_smoothing(config, cime):
    """Return the suggested RMAX and FOLD for the ocean grid."""
    from mom6_forge import mapping
    _, ocn_mesh_path = ocn_grid_and_mesh(config, cime)
    return mapping.get_suggested_smoothing_params(ocn_mesh_path)


def mapping_dir(config):
    """Return the mapping folder of the custom grid directory, created if missing."""
    path = layout.mapping_dir(config["CUSTOM_GRID_PATH"])
    os.makedirs(path, exist_ok=True)
    return path


def map_arguments(config, cime, rmax, fold):
    """Return the arguments of make_maps for a configuration, as text and numbers."""
    rof_grid, rof_mesh_path = rof_grid_and_mesh(config, cime)
    ocn_grid, ocn_mesh_path = ocn_grid_and_mesh(config, cime)
    return dict(rof_mesh_path=str(rof_mesh_path), ocn_mesh_path=str(ocn_mesh_path),
                output_dir=str(mapping_dir(config)), prefix=f"{rof_grid}_to_{ocn_grid}_map",
                rmax=rmax, fold=fold)


def make_maps(rof_mesh_path, ocn_mesh_path, output_dir, prefix, rmax, fold):
    """Make the nearest neighbor map and the smoothed map from the runoff mesh to the ocean
    mesh, and return the status of the new map (see the module's description).

    mom6_forge's mapping module prints its progress to the standard output.
    """
    from mom6_forge import mapping
    mapping.gen_rof_maps(rof_mesh_path=rof_mesh_path, ocn_mesh_path=ocn_mesh_path,
                         output_dir=output_dir, mapping_file_prefix=prefix, rmax=rmax,
                         fold=fold)
    nn_map = mapping.get_nn_map_filepath(mapping_file_prefix=prefix, output_dir=output_dir)
    nnsm_map = mapping.get_smoothed_map_filepath(mapping_file_prefix=prefix,
                                                 output_dir=output_dir, rmax=rmax, fold=fold)
    return f"CUSTOM:{nn_map},{nnsm_map}"


def generate(config, cime, rmax, fold):
    """Make a new runoff to ocean map in this process and return its status."""
    return make_maps(**map_arguments(config, cime, rmax, fold))


class RunoffMap(Tool):
    """The runoff to ocean map tool: use the standard map, generate a new one, or go on
    without a map."""

    def __init__(self, cime, check=None):
        """Create the tool.

        Parameters
        ----------
        cime : CIME_interface
            CIME's interface, for the maps and meshes.
        check : callable, optional
            check(name, value) returns None if RMAX or FOLD may take the value, else a message,
            e.g., from the constraints on ROF_OCN_MAPPING_RMAX and ROF_OCN_MAPPING_FOLD.
        """
        super().__init__("runoff_map", "Runoff to ocean map", INPUTS,
                         actions=(("standard", "Use Standard Map"),
                                  ("new", "Generate New Map"),
                                  ("generate", "Run Mapping Generator"),
                                  ("skip", "Continue Without a Map")), cancellable=True)
        self.cime, self.check = cime, check
        #: The user's choice: "standard", "new", "skip" or None.
        self.choice = None
        #: The smoothing parameters, by the names of their variables.
        self.smoothing = {"ROF_OCN_MAPPING_RMAX": None, "ROF_OCN_MAPPING_FOLD": None}
        #: The status of the map, or None (see the module's description).
        self.status = None

    def reset(self):
        """Forget the runs, the choice, the smoothing and the map."""
        super().reset()
        self.choice, self.status = None, None
        self.smoothing = dict.fromkeys(self.smoothing)

    def provides(self):
        """Return the status of the map, which the case creator reads."""
        return {"ROF_OCN_MAPPING_STATUS": self.status}

    def fields(self, config):
        """Return RMAX and FOLD once the user chose a new map."""
        if self.choice != "new":
            return ()
        labels = {"ROF_OCN_MAPPING_RMAX": "Smoothing Rmax (km)",
                  "ROF_OCN_MAPPING_FOLD": "Smoothing Fold (km)"}
        return tuple(Field(name=name, kind=NUMBER, label=labels[name],
                           text="" if value is None else str(value))
                     for name, value in self.smoothing.items())

    def shown(self, action, config):
        """Show the generator once the user chose a new map."""
        return action != "generate" or self.choice == "new"

    def set_field(self, name, text):
        """Set RMAX or FOLD from text."""
        if name not in self.smoothing:
            return f"The tool has no field {name!r}."
        if text.strip() == "":
            self.smoothing[name] = None
            return None
        try:
            value = float(text)
        except ValueError:
            return f"{name} cannot be {text!r}: it is not a real number."
        problem = None if self.check is None else self.check(name, value)
        if problem is None:
            self.smoothing[name] = value
        return problem

    def available(self, action, config):
        """Return False for the standard map when CESM has none."""
        if action == "standard":
            return standard_map_exists(config, self.cime)
        return True

    def missing(self, action, config):
        """Return the missing inputs, and RMAX and FOLD for a new map."""
        missing = [name for name in ("CUSTOM_GRID_PATH", "OCN_GRID_MODE", "CUSTOM_ROF_GRID")
                   if config.get(name) is None]
        if action == "generate":
            missing += [name for name, value in self.smoothing.items() if value is None]
        return missing

    def run(self, action, config, log, cancel):
        """Choose the standard map; choose a new map, with the suggested smoothing; generate
        the new map, in a new process, so that its output reaches the panel and Cancel stops
        it; or go on without a map."""
        if action == "skip":
            self.choice, self.status = "skip", "skip"
            return ToolResult(True, "The case gets no runoff to ocean map. Before running it, "
                                    "set ROF2OCN_LIQ_RMAPNAME and ROF2OCN_ICE_RMAPNAME to a "
                                    "map, e.g., with xmlchange.")
        if action == "standard":
            if not standard_map_exists(config, self.cime):
                return ToolResult(False, "No standard mapping exists between the selected "
                                         "runoff grid and the custom ocean grid. Please "
                                         "generate a new mapping.")
            self.choice, self.status = "standard", "Standard"
            return ToolResult(True, "The standard map will be used.")
        if action == "new":
            self.choice, self.status = "new", None
            rmax, fold = suggested_smoothing(config, self.cime)
            self.smoothing.update(ROF_OCN_MAPPING_RMAX=rmax, ROF_OCN_MAPPING_FOLD=fold)
            return ToolResult(True, f"Suggested Rmax {rmax} and Fold {fold}. Change them if "
                                    f"needed, then run the mapping generator.")
        self.status = None
        log("Generating the runoff to ocean map. This may take a while.")
        arguments = map_arguments(config, self.cime, self.smoothing["ROF_OCN_MAPPING_RMAX"],
                                  self.smoothing["ROF_OCN_MAPPING_FOLD"])
        try:
            status = run_function(f"{__name__}:make_maps", arguments, log, cancel)
        except FunctionFailed as error:
            if "maps no runoff at all" not in str(error):
                raise
            # mom6_forge's check that the map takes the runoff somewhere
            return ToolResult(False, "The ocean grid has no coast, e.g., a flat bottom with no "
                                     "land, so the runoff has nowhere to go. Add land to the "
                                     "bathymetry in the mom6_forge notebook and confirm that "
                                     "stage again, or continue without a map.")
        self.status = status
        files = tuple(status[len("CUSTOM:"):].split(","))
        return ToolResult(True, f"Generated the maps {', '.join(files)}.")

    def confirmable(self, config):
        """Return whether a map was chosen for the current inputs."""
        if self.status is None:
            return False, ("Run the mapping generator." if self.choice == "new" else
                           "Use the standard map, generate a new one, or continue without a "
                           "map.")
        return super().confirmable(config)
