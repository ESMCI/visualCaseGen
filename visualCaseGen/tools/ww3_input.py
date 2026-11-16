"""The WW3 input files of a new ocean grid, when the waves use that grid.

The files are the grid preprocessor's *.inp files, written to the wav folder of the custom grid
directory (see custom_grid_layout). They are made from the new ocean grid's supergrid and
topography, with the minimum depth that the topography file records, so that the wave model's
land mask matches the ocean's. The case creator copies them to the case's run directory. The
tool writes them in a new process, so that mom6_forge's output reaches its panel.
"""

from ProConPy.frontends.tools import Tool, ToolResult, run_function
from visualCaseGen import custom_grid_layout as layout

#: The configuration values that the tool reads, in the order of layout.new_grid.
INPUTS = ("CUSTOM_GRID_PATH", "CUSTOM_OCN_GRID_NAME", "MB_ATTEMPT_ID")


class InputsMissing(RuntimeError):
    """A file that the WW3 input files are made from is missing or incomplete."""


def generate(config):
    """Write the WW3 input files of a configuration's new ocean grid in this process, and
    return a message that says where (see write_files)."""
    grid_path, grid_alias, attempt_id = layout.new_grid(config)
    return write_files(str(grid_path), grid_alias, attempt_id)


def write_files(custom_grid_path, grid_alias, attempt_id):
    """Write the WW3 input files of the new ocean grid of a custom grid directory, and return
    a message that says where.

    Raise InputsMissing, with a message for the user, if the new ocean grid's files are
    missing or the topography records no minimum depth.

    Parameters
    ----------
    custom_grid_path : str
        The custom grid directory.
    grid_alias, attempt_id : str
        The name of the new ocean grid, and the id of the mom6_forge attempt that made it.
    """
    import xarray as xr
    from mom6_forge.grid import Grid
    from mom6_forge.topo import Topo

    paths = (custom_grid_path, grid_alias, attempt_id)
    supergrid_file, topo_file = layout.supergrid_file(*paths), layout.topo_file(*paths)
    wave_dir = layout.wav_dir(custom_grid_path)
    for f in (supergrid_file, topo_file):
        if not f.exists():
            raise InputsMissing(
                "The custom ocean grid files were not found. Please complete the custom "
                f"ocean grid stage first. Missing file: {f}")
    with xr.open_dataset(topo_file) as ds_topo:
        if "min_depth" not in ds_topo.attrs:
            raise InputsMissing(
                f"The topography file {topo_file} does not record a 'min_depth' "
                "attribute. Please regenerate the custom ocean grid with mom6_forge.")
        min_depth = float(ds_topo.attrs["min_depth"])
    grid = Grid.from_supergrid(supergrid_file.as_posix())
    topo = Topo.from_topo_file(grid, topo_file.as_posix(), min_depth=min_depth)
    wave_dir.mkdir(parents=True, exist_ok=True)
    topo.write_ww3_input(wave_dir.as_posix(), grid_alias=grid_alias)
    return f"WW3 input files written to {wave_dir} (min_depth={min_depth})."


def write(custom_grid_path, grid_alias, attempt_id):
    """Write the WW3 input files (see write_files), and return (True, where they are), or
    (False, what is missing)."""
    try:
        return True, write_files(custom_grid_path, grid_alias, attempt_id)
    except InputsMissing as error:
        return False, str(error)


class WW3Inputs(Tool):
    """The tool that writes the WW3 input files."""

    def __init__(self):
        super().__init__("ww3_input", "WW3 input files", INPUTS,
                         actions=(("generate", "Generate WW3 input files"),),
                         cancellable=True)

    def run(self, action, config, log, cancel):
        """Write the files, in a new process."""
        grid_path, grid_alias, attempt_id = layout.new_grid(config)
        ok, message = run_function(f"{__name__}:write", dict(
            custom_grid_path=str(grid_path), grid_alias=grid_alias, attempt_id=attempt_id),
            log, cancel)
        if ok:
            log(message)
        return ToolResult(ok, message)
