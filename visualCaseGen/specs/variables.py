"""The kernel variables of the CESM configuration, built from CIME's catalogs.

The variables consist of:
 - the modes and filters of the compset and grid choices, e.g., COMPSET_MODE and
   COMP_OCN_FILTER.
 - the entry points COMPSET_ALIAS and GRID.
 - the start time INITTIME, and for each component class c: COMP_<c> (the model),
   COMP_<c>_PHYS (its physics) and COMP_<c>_OPTION (the set of its options).
 - the component grids ATM_GRID, LND_GRID, OCN_GRID, ICE_GRID, ROF_GRID, GLC_GRID, WAV_GRID
   and the mask grid MASK_GRID.
COMP_<c>_OPTION includes the value "(none)", which stands for no option. A constraint of the
tables makes "(none)" exclude every other option and keeps the set from being empty.
OCN_GRID, ICE_GRID, MASK_GRID and WAV_GRID include the value "(new)", which stands for an ocean
grid made in the session. Its name is chosen during the session, so it is not a value.
"""

from types import MappingProxyType

from ProConPy.kernel.spec import OneOfVar, SomeOfVar
from visualCaseGen.specs.cime_catalog import CLASSES, NULL

#: The option value that stands for no option.
NONE = "(none)"

#: The grid value that stands for an ocean grid made in the session.
NEW = "(new)"

#: The values of a model filter, e.g., COMP_OCN_FILTER, that keep every compset, and that keep
#: the compsets in which the class is a stub or a dead model.
FILTER_ANY, FILTER_NONE = "any", "none"

#: The grid variables of each of CIME's grid names.
GRID_VARIABLES = MappingProxyType({
    "atm": ("ATM_GRID",), "lnd": ("LND_GRID",), "ocnice": ("OCN_GRID", "ICE_GRID"),
    "rof": ("ROF_GRID",), "glc": ("GLC_GRID",), "wav": ("WAV_GRID",)})


def is_dead(model):
    """Return True for a dead model, e.g., xatm: a model that CESM uses to test the coupling,
    whose name starts with x."""
    return model.startswith("x")


def model_kind(c, model):
    """Return the kind of a model of class c: "stub" for s<class>, e.g., satm, "data" for
    d<class>, "" for a dead model, e.g., xatm, and "active" for the others."""
    if model == f"s{c.lower()}":
        return "stub"
    if model == f"d{c.lower()}":
        return "data"
    return "" if is_dead(model) else "active"


def _active(models):
    """Return the models of a class without the dead ones, e.g., xatm."""
    return [m for m in models if not is_dead(m)]


def variables(catalog, extra_values=None):
    """Return the variables by name, and the values added from extra_values.

    Parameters
    ----------
    catalog : Catalog
        CIME's catalogs.
    extra_values : dict of str to list, optional
        Values to add to variables, e.g., the literals that constraints compare them with. The
        values of a COMP_<c>_OPTION are single options.

    Returns
    -------
    dict of str to Var, and dict of str to list
        The variables, and for each variable the values that extra_values added.
    """
    values = {}

    def add(name, items):
        values[name] = list(dict.fromkeys(items))

    add("COMPSET_MODE", ["Standard", "Custom"])
    add("SUPPORT_LEVEL", ["All", "Supported"])
    for c in CLASSES:
        add(f"COMP_{c}_FILTER", [FILTER_ANY] + [
            m for m in _active(catalog.models[c]) if model_kind(c, m) != "stub"]
            + [FILTER_NONE])
    add("COMPSET_ALIAS", [s.alias for s in catalog.compsets])
    add("INITTIME", catalog.inittimes)
    for c in CLASSES:
        models = _active(catalog.models[c])
        models += [s.components[c][0] for s in catalog.compsets]
        add(f"COMP_{c}", models)
        add(f"COMP_{c}_PHYS", [p for m in values[f"COMP_{c}"] for p in catalog.physics[m]])
        add(f"COMP_{c}_OPTION", [NONE] + catalog.option_order[c])
    add("GRID_MODE", ["Standard", "Custom"])
    add("GRID", [e.alias for e in catalog.entries])
    for name, grid_variables in GRID_VARIABLES.items():
        items = [NULL] + list(catalog.domains[name])
        items += [e.grids[name] for e in catalog.entries if name in e.grids]
        items += [value for grid, _, value in catalog.defaults if grid == name]
        # A custom grid gives a data ocean, and a land other than clm, the atmosphere grid
        if name in ("lnd", "ocnice"):
            items += list(catalog.domains["atm"])
        # A new ocean grid gives the ice and mask grids, and may give the wave grid
        if name in ("ocnice", "wav"):
            items.append(NEW)
        for variable in grid_variables:
            add(variable, items)
    add("MASK_GRID", values["OCN_GRID"] + [e.mask for e in catalog.entries if e.mask])
    add("OCN_GRID_MODE", ["Standard", "Create New"])
    add("WAV_GRID_MODE", ["Custom Ocean Grid", "Standard"])
    add("LND_GRID_MODE", ["Standard", "Modified"])
    added = {}
    for name, items in (extra_values or {}).items():
        if name in values:
            new = [x for x in items if x not in values[name]]
            if new:
                added[name] = new
                values[name] += new
    result = {}
    for name, items in values.items():
        if name.endswith("_OPTION"):
            result[name] = SomeOfVar(name, items, separator="%")
        else:
            result[name] = OneOfVar(name, items)
    return result, added
