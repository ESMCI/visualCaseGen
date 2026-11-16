"""The layout of a custom grid directory, i.e., where the tools of the custom grids write their
files and where the case creator finds them.

A custom grid directory, e.g., /glade/work/me/grids/panama, holds a folder per component:
 - ocn: the new MOM6 grid, i.e., its supergrid, topography, vertical grid and ESMF mesh,
   e.g., ocean_topog_panama_ocn_3f2a1b.nc. The suffix is the name of the new ocean grid and the
   id of the mom6_forge attempt that made the files (see new_grid).
 - ice: the CICE grid of the new ocean grid.
 - wav: the WW3 input files of the new ocean grid.
 - lnd: the configuration and output of the CLM tools, e.g., mesh_mask_modifier.cfg and
   0.9x1.25_mesh_mask_modifier.nc.
 - mapping: the runoff to ocean maps.
The functions return paths and create nothing.
"""

from pathlib import Path

#: The folder of the mom6_forge notebooks, relative to the working directory.
NOTEBOOKS = Path("mom6_forge_notebooks")


def ocn_dir(grid_path):
    """Return the folder of the new ocean grid's files.

    Parameters
    ----------
    grid_path : str or Path
        The custom grid directory.
    """
    return Path(grid_path) / "ocn"


def ice_dir(grid_path):
    """Return the folder of the CICE grid file."""
    return Path(grid_path) / "ice"


def wav_dir(grid_path):
    """Return the folder of the WW3 input files."""
    return Path(grid_path) / "wav"


def lnd_dir(grid_path):
    """Return the folder of the CLM tools' configuration and output files."""
    return Path(grid_path) / "lnd"


def mapping_dir(grid_path):
    """Return the folder of the runoff to ocean maps."""
    return Path(grid_path) / "mapping"


def new_grid(config):
    """Return what the paths of a new ocean grid's files are made of: the custom grid
    directory, the name of the new ocean grid and the id of the mom6_forge attempt, read from a
    configuration (see visualCaseGen.configuration). The functions of the files take them in
    this order, e.g., topo_file(*new_grid(config))."""
    return config["CUSTOM_GRID_PATH"], config["CUSTOM_OCN_GRID_NAME"], config["MB_ATTEMPT_ID"]


def nc_suffix(ocn_grid_name, attempt_id):
    """Return the end of the name of a new ocean grid's files, e.g., "panama_ocn_3f2a1b.nc".

    Parameters
    ----------
    ocn_grid_name : str
        The name of the new ocean grid.
    attempt_id : str or None
        The id of the mom6_forge attempt that made the files.
    """
    return f"{ocn_grid_name}_{attempt_id}.nc"


def supergrid_file(grid_path, ocn_grid_name, attempt_id):
    """Return the supergrid file of a new ocean grid."""
    return ocn_dir(grid_path) / f"ocean_hgrid_{nc_suffix(ocn_grid_name, attempt_id)}"


def topo_file(grid_path, ocn_grid_name, attempt_id):
    """Return the topography file of a new ocean grid."""
    return ocn_dir(grid_path) / f"ocean_topog_{nc_suffix(ocn_grid_name, attempt_id)}"


def vgrid_file(grid_path, ocn_grid_name, attempt_id):
    """Return the vertical grid file of a new ocean grid."""
    return ocn_dir(grid_path) / f"ocean_vgrid_{nc_suffix(ocn_grid_name, attempt_id)}"


def esmf_mesh_file(grid_path, ocn_grid_name, attempt_id):
    """Return the ESMF mesh file of a new ocean grid."""
    return ocn_dir(grid_path) / f"ESMF_mesh_{nc_suffix(ocn_grid_name, attempt_id)}"


def cice_grid_file(grid_path, ocn_grid_name, attempt_id):
    """Return the CICE grid file of a new ocean grid."""
    return ice_dir(grid_path) / f"cice_grid_{nc_suffix(ocn_grid_name, attempt_id)}"


def notebook_file(ocn_grid_name, attempt_id):
    """Return the mom6_forge notebook of an attempt, relative to the working directory."""
    return NOTEBOOKS / f"mom6_forge_{ocn_grid_name}_{attempt_id}.ipynb"


def clm_tool_config(grid_path, tool_name):
    """Return the configuration file of a CLM tool, e.g., lnd/fsurdat_modifier.cfg.

    Parameters
    ----------
    grid_path : str or Path
        The custom grid directory.
    tool_name : str
        The name of the tool: mesh_mask_modifier or fsurdat_modifier.
    """
    return lnd_dir(grid_path) / f"{tool_name}.cfg"


def clm_tool_output(grid_path, base_lnd_grid, tool_name):
    """Return the file that a CLM tool writes, e.g., lnd/0.9x1.25_fsurdat_modifier.nc.

    Parameters
    ----------
    grid_path : str or Path
        The custom grid directory.
    base_lnd_grid : str
        The land grid that the tool modifies.
    tool_name : str
        The name of the tool: mesh_mask_modifier or fsurdat_modifier.
    """
    return lnd_dir(grid_path) / f"{base_lnd_grid}_{tool_name}.nc"
