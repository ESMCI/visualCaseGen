"""The kernel variables of the CESM configuration that are declared by hand.

They are the variables that are not built from CIME's catalogs (see variables). Some of them
are also CIME XML variables of the case, e.g., CASEROOT, OCN_NX and OCN_NY, but most are not.
They consist of:
 - the parameters of a new ocean grid, its initial conditions and the land surface data,
   e.g., OCN_NX, T_REF and LND_SOIL_COLOR, which the constraints restrict.
 - the paths and names that the tools of the custom grids and the case creator read, e.g.,
   CUSTOM_GRID_PATH and CASEROOT. The solver does not see them.
 - the machine that the case runs on, whose values are the machines of CIME's catalogs.
The smoothing parameters of a new runoff to ocean map, ROF_OCN_MAPPING_RMAX and
ROF_OCN_MAPPING_FOLD, are in no stage, since a map is only generated when no standard one
exists. They cannot be assigned. The tool that generates a map checks its values against their
constraints with session.valid.

The module also gives the defaults of some variables from the catalogs. A default is a proposal:
the user applies it with the stage's Defaults button, except in the stages with auto-defaults,
e.g., the launch, which apply it when they become active.
"""

import dataclasses
from types import MappingProxyType

from ProConPy.kernel.spec import BoolVar, ExternalVar, NumericVar, OneOfVar
from visualCaseGen.specs.cime_catalog import CLASSES
from visualCaseGen.specs.variables import FILTER_ANY

#: The defaults of variables from the catalogs.
DEFAULTS = MappingProxyType({
    **{f"COMP_{c}_FILTER": FILTER_ANY for c in CLASSES},
    "ATM_GRID": "0.9x1.25",
    "LND_GRID": "0.9x1.25",
    # The glacier grid that CIME's default-grid rules give a glacier component
    "GLC_GRID": "gris4",
})


def inputs(catalog):
    """Return the variables declared by hand, by name.

    Parameters
    ----------
    catalog : Catalog
        CIME's catalogs, for the machines.
    """
    machine = catalog.machine if catalog.machine in catalog.machines else None
    declared = [
        # A new ocean grid
        OneOfVar("OCN_GRID_EXTENT", ["Global", "Regional"]),
        BoolVar("OCN_CYCLIC_X", label="zonally reentrant"),
        NumericVar("OCN_NX", "int", label="number of cells in the x direction"),
        NumericVar("OCN_NY", "int", label="number of cells in the y direction"),
        NumericVar("OCN_LENX", "real", label="grid length in the x direction"),
        NumericVar("OCN_LENY", "real", label="grid length in the y direction"),
        ExternalVar("CUSTOM_OCN_GRID_NAME", word_only=True, label="name of the new ocean grid"),
        # Its initial conditions
        OneOfVar("OCN_IC_MODE", ["Simple", "From File"]),
        NumericVar("T_REF", "real", label="reference temperature"),
        ExternalVar("TEMP_SALT_Z_INIT_FILE", label="initial temperature and salinity file"),
        ExternalVar("IC_PTEMP_NAME", label="name of the potential temperature variable"),
        ExternalVar("IC_SALT_NAME", label="name of the salinity variable"),
        # A modified land grid: the mesh mask and the surface data
        ExternalVar("INPUT_MASK_MESH", label="land mesh file"),
        ExternalVar("LAND_MASK", label="land mask file"),
        ExternalVar("LAT_VAR_NAME", word_only=True, default="lats"),
        ExternalVar("LON_VAR_NAME", word_only=True, default="lons"),
        ExternalVar("LAT_DIM_NAME", word_only=True, default="lsmlat"),
        ExternalVar("LON_DIM_NAME", word_only=True, default="lsmlon"),
        ExternalVar("INPUT_FSURDAT", label="surface data file"),
        ExternalVar("FSURDAT_AREA_SPEC", label="corner coordinates or mask file"),
        BoolVar("FSURDAT_IDEALIZED", label="idealized surface data"),
        NumericVar("LND_DOM_PFT", "int", label="dominant plant or crop functional type"),
        NumericVar("LND_SOIL_COLOR", "int", label="soil color"),
        NumericVar("LND_STD_ELEV", "real", label="standard deviation of elevation"),
        NumericVar("LND_MAX_SAT_AREA", "real", label="maximum fraction of saturated area"),
        BoolVar("LND_INCLUDE_NONVEG", label="include non-vegetation land units"),
        # A new runoff to ocean map
        NumericVar("ROF_OCN_MAPPING_RMAX", "real", label="smoothing radius, in km"),
        NumericVar("ROF_OCN_MAPPING_FOLD", "real", label="e-folding distance, in km"),
        # The custom grid and the case
        ExternalVar("CUSTOM_GRID_PATH", label="directory of the custom grid files"),
        ExternalVar("CASEROOT", label="case directory"),
        OneOfVar("MACHINE", list(catalog.machines), default=machine),
    ]
    return {variable.name: variable for variable in declared}


def with_defaults(variables):
    """Return variables from the catalogs with the defaults of DEFAULTS, by name.

    A default that is not a value of its variable, e.g., a grid that another CESM version does
    not have, is left out.

    Parameters
    ----------
    variables : dict of str to Var
        The variables, by name.
    """
    result = dict(variables)
    for name, default in DEFAULTS.items():
        variable = result.get(name)
        if variable is not None and default in variable.values:
            result[name] = dataclasses.replace(variable, default=default)
    return result
