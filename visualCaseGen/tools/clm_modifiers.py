"""CESM's CLM tools that modify a land grid: the mesh mask modifier and the fsurdat modifier.

Each tool reads a configuration file and writes one file, both in the lnd folder of the custom
grid directory (see custom_grid_layout). Its executable is in the CESM checkout, under
components/clm/tools/modify_input_files.

The module also gives the default inputs of the tools, which the kernel GUI suggests: the mesh
of the base land grid, the surface data of the land grid and start time, and the area of a land
mask.
"""

import os
from pathlib import Path

from ProConPy.frontends.screen import MATRIX, Field
from ProConPy.frontends.tools import Tool, ToolResult, run_subprocess
from visualCaseGen import custom_grid_layout as layout

#: The name of the mesh mask modifier.
MESH_MASK_MODIFIER = "mesh_mask_modifier"
#: The name of the fsurdat modifier.
FSURDAT_MODIFIER = "fsurdat_modifier"

#: The configuration values that the mesh mask modifier needs.
MESH_MASK_INPUTS = ("INPUT_MASK_MESH", "LAND_MASK", "LAT_VAR_NAME", "LON_VAR_NAME",
                    "LAT_DIM_NAME", "LON_DIM_NAME")
#: The configuration values that the fsurdat modifier needs.
FSURDAT_INPUTS = ("INPUT_FSURDAT", "FSURDAT_AREA_SPEC", "FSURDAT_IDEALIZED", "LND_DOM_PFT",
                  "LND_SOIL_COLOR", "LND_STD_ELEV", "LND_MAX_SAT_AREA", "LND_INCLUDE_NONVEG")

#: The rows of the fsurdat matrix, with the value of each month at the start.
MATRIX_ROWS = (("lai", 3.0), ("sai", 1.0), ("hgt_top", 1.0), ("hgt_bot", 0.5))
#: The columns of the fsurdat matrix, the months.
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def start_time(config):
    """Return the start time of the compset, e.g., 1850 or HIST: INITTIME, or else the first
    part of the compset long name, or None if neither is known."""
    inittime = config.get("INITTIME")
    if inittime is None:
        lname = config.get("COMPSET_LNAME")
        inittime = lname.split("_")[0] if lname else None
    return inittime


def is_transient(inittime):
    """Return True if a start time is transient, i.e., HIST or a scenario such as SSP585, and
    False if it is not or is None."""
    return inittime is not None and (inittime == "HIST" or "SSP" in inittime)


def default_mask_mesh(config, cime):
    """Return the mesh file of the base land grid, if it exists, or None."""
    domain = cime.domains["lnd"].get(config.get("CUSTOM_LND_GRID"))
    if domain is None:
        return None
    mesh_path = domain.mesh
    din_loc_root = cime.din_loc_root
    if "DIN_LOC_ROOT" in mesh_path and din_loc_root:
        mesh_path = mesh_path.replace("$DIN_LOC_ROOT", din_loc_root).replace(
            "${DIN_LOC_ROOT}", din_loc_root)
    return mesh_path if os.path.exists(mesh_path) else None


def default_fsurdat(config, cime):
    """Return the surface data file of the base land grid and start time, if it exists, or
    None. A transient start time uses the 1850 surface data."""
    inittime = start_time(config)
    if inittime is None:
        return None
    if is_transient(inittime):
        inittime = "1850"
    path = cime.clm_fsurdat.get(inittime, {}).get(config.get("CUSTOM_LND_GRID"))
    if path is None:
        return None
    path = path.lstrip("\n")
    if Path(path).exists():
        return path
    if cime.din_loc_root and (full := Path(cime.din_loc_root, path)).exists():
        return str(full)
    return None


def default_area_spec(config):
    """Return the area of the land mask file, as FSURDAT_AREA_SPEC gives it, if the file
    exists, or None."""
    land_mask = config.get("LAND_MASK")
    return f"mask_file:{land_mask}" if land_mask and Path(land_mask).exists() else None


def executable(srcroot, tool_name):
    """Return the path of a CLM tool in a CESM checkout."""
    return os.path.join(srcroot, "components", "clm", "tools", "modify_input_files", tool_name)


def mesh_mask_config(config, output_file):
    """Return the text of the mesh mask modifier's configuration file.

    Parameters
    ----------
    config : Mapping
        The configuration.
    output_file : Path
        The mesh mask that the tool writes.
    """
    return (
        f"[modify_input]\n"
        f'mesh_mask_in = {config["INPUT_MASK_MESH"]}\n'
        f"mesh_mask_out = {output_file}\n"
        f'landmask_file = {config["LAND_MASK"]}\n'
        f'lat_dimname = {config["LAT_DIM_NAME"]}\n'
        f'lon_dimname = {config["LON_DIM_NAME"]}\n'
        f'lat_varname = {config["LAT_VAR_NAME"]}\n'
        f'lon_varname = {config["LON_VAR_NAME"]}\n'
        f'lon_type = 360\n'
    )


def fsurdat_config(config, output_file, matrix):
    """Return the text of the fsurdat modifier's configuration file.

    The area to modify is given by FSURDAT_AREA_SPEC: "coords:" with the south, north, west
    and east bounds, or "mask_file:" with a land mask file.

    Parameters
    ----------
    config : Mapping
        The configuration.
    output_file : Path
        The surface data file that the tool writes.
    matrix : dict of str to sequence of float
        The monthly values of lai, sai, hgt_top and hgt_bot.
    """
    def set_val(val):
        return str(val) if val not in [None, ""] else "UNSET"

    text = (
        f"[modify_fsurdat_basic_options]\n"
        f'fsurdat_in = {config["INPUT_FSURDAT"]}\n'
        f"fsurdat_out = {output_file}\n"
        f'idealized = {config["FSURDAT_IDEALIZED"]}\n'
        f"process_subgrid_section = False\n"
        f"process_var_list_section = False\n"
    )
    area_spec = config["FSURDAT_AREA_SPEC"]
    if area_spec.startswith("coords:"):
        coords = area_spec[7:].split(",")
        text += (
            f"lnd_lat_1 = {coords[0]}\n"
            f"lnd_lat_2 = {coords[1]}\n"
            f"lnd_lon_1 = {coords[2]}\n"
            f"lnd_lon_2 = {coords[3]}\n"
            f'landmask_file = UNSET\n'
            f'lon_type = 360\n'
        )
    elif area_spec.startswith("mask_file:"):
        text += (
            f"lnd_lat_1 = -90.0\n"
            f"lnd_lat_2 = 90.0\n"
            f"lnd_lon_1 = 0.0\n"
            f"lnd_lon_2 = 360.0\n"
            f'landmask_file = {area_spec[10:]}\n'
            f'lon_type = 360\n'
        )
    else:
        raise ValueError("Invalid FSURDAT_AREA_SPEC value")

    lai, sai, hgt_top, hgt_bot = (" ".join(str(v) for v in matrix[row])
                                  for row, _ in MATRIX_ROWS)
    text += (
        f"lat_dimname = UNSET\n"
        f"lon_dimname = UNSET\n"
        f'dom_pft = {set_val(config["LND_DOM_PFT"])}\n'
        f"evenly_split_cropland = False\n"
        f"lai = {lai}\n"
        f"sai = {sai}\n"
        f"hgt_top = {hgt_top}\n"
        f"hgt_bot = {hgt_bot}\n"
        f'soil_color = {set_val(config["LND_SOIL_COLOR"])}\n'
        f'std_elev = {set_val(config["LND_STD_ELEV"])}\n'
        f'max_sat_area = {set_val(config["LND_MAX_SAT_AREA"])}\n'
        f'include_nonveg = {set_val(config["LND_INCLUDE_NONVEG"])}\n'
    )
    return text


def prepare(config, tool_name):
    """Create the lnd folder of the custom grid directory, and return the tool's configuration
    file and output file."""
    grid_path = Path(config["CUSTOM_GRID_PATH"])
    # The custom grid directory itself is created only if missing, as the tool expects
    if not grid_path.exists():
        grid_path.mkdir()
    lnd_dir = layout.lnd_dir(grid_path)
    if not lnd_dir.exists():
        lnd_dir.mkdir()
    return (layout.clm_tool_config(grid_path, tool_name),
            layout.clm_tool_output(grid_path, config["CUSTOM_LND_GRID"], tool_name))


class ClmModifier(Tool):
    """A CLM tool of a modified land grid, run as a subprocess. A subclass gives the text of
    its configuration file."""

    def __init__(self, tool_name, inputs, srcroot):
        """Create the tool.

        Parameters
        ----------
        tool_name : str
            MESH_MASK_MODIFIER or FSURDAT_MODIFIER.
        inputs : tuple of str
            The configuration values that the tool needs, besides the custom grid directory
            and the base land grid.
        srcroot : str
            The CESM checkout.
        """
        super().__init__(tool_name, tool_name, inputs + ("CUSTOM_GRID_PATH", "CUSTOM_LND_GRID"),
                         actions=(("run", f"Run {tool_name}"),), cancellable=True)
        self.srcroot = srcroot

    def config_text(self, config, output_file):
        """Return the text of the tool's configuration file."""
        raise NotImplementedError

    def run(self, action, config, log, cancel):
        """Write the configuration file and run the tool."""
        config_file, output_file = prepare(config, self.name)
        config_file.write_text(self.config_text(config, output_file))
        if output_file.exists():
            output_file.unlink()
        exe = executable(self.srcroot, self.name)
        if not os.path.exists(exe):
            raise RuntimeError(f"Cannot find {self.name} tool!")
        log(f"Running {exe} {config_file}")
        code = run_subprocess([exe, str(config_file)], log, cancel)
        if output_file.exists():
            return ToolResult(True, f"The {self.name} tool has generated the file {output_file}")
        return ToolResult(False, f"The {self.name} tool has failed to generate the file "
                                 f"(exit code {code}).")


class MeshMaskModifier(ClmModifier):
    """The mesh mask modifier, which writes the land mask into the mesh of the land grid."""

    def __init__(self, srcroot):
        super().__init__(MESH_MASK_MODIFIER, MESH_MASK_INPUTS, srcroot)

    def config_text(self, config, output_file):
        return mesh_mask_config(config, output_file)


class FsurdatModifier(ClmModifier):
    """The fsurdat modifier, which changes the surface data of the land grid. Its field is the
    matrix of the monthly values of lai, sai, hgt_top and hgt_bot."""

    def __init__(self, srcroot):
        super().__init__(FSURDAT_MODIFIER, FSURDAT_INPUTS, srcroot)
        #: The monthly values, by row.
        self.matrix = {row: [value] * len(MONTHS) for row, value in MATRIX_ROWS}

    def fields(self, config):
        """Return the matrix."""
        rows = tuple(row for row, _ in MATRIX_ROWS)
        cells = tuple(tuple(str(v) for v in self.matrix[row]) for row in rows)
        return (Field(name="FSURDAT_MATRIX", kind=MATRIX, label="Monthly values", rows=rows,
                      columns=MONTHS, cells=cells),)

    def set_field(self, name, text):
        """Set a cell of the matrix, named FSURDAT_MATRIX/<row>/<month number> (see
        screen.cell_name)."""
        parts = name.split("/")
        rows = [row for row, _ in MATRIX_ROWS]
        if (len(parts) != 3 or parts[0] != "FSURDAT_MATRIX" or parts[1] not in rows
                or not parts[2].isdigit() or not 1 <= int(parts[2]) <= len(MONTHS)):
            return f"The tool has no field {name!r}."
        try:
            value = float(text)
        except ValueError:
            return f"{text!r} is not a number."
        self.matrix[parts[1]][int(parts[2]) - 1] = value
        return None

    def reset(self):
        """Forget the runs and the values of the matrix."""
        super().reset()
        self.matrix = {row: [value] * len(MONTHS) for row, value in MATRIX_ROWS}

    def config_text(self, config, output_file):
        return fsurdat_config(config, output_file, self.matrix)
