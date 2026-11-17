"""Names and texts that visualCaseGen derives from a session of the CESM spec.

They consist of:
 - the compset long name, e.g., "2000_CAM60_CLM50%SP_CICE%PRES_DOCN%DOM_MOSART_SGLC_SWAV",
   and a class's options in it, e.g., "%SP".
 - the grid long name, e.g.,
   "a%0.9x1.25_l%0.9x1.25_oi%tx2_3v2_r%r05_g%gris4_w%wgx3v7_z%null_m%tx2_3v2", with the grids
   by CIME's keys: a for the atmosphere, l for the land, oi for the ocean and ice, r for the
   runoff, g for the glacier, w for the wave, z for the integrated assessment model and m for
   the mask.
 - the grids of a custom grid, by the names that the tools of the custom grids and the case
   creator read, e.g., CUSTOM_OCN_GRID (see names).
 - the tooltips of the options of a variable, i.e., the descriptions that CIME gives.
Each is computed when it is asked for, from the session's configuration and implied values and
from CIME's catalogs. Nothing is kept.

A new ocean grid has the value "(new)" in the configuration. Its name, CUSTOM_OCN_GRID_NAME,
takes the place of "(new)" in the derived names.
"""

import re
from collections.abc import Mapping
from types import MappingProxyType

from visualCaseGen.specs.cime_catalog import CLASSES, NULL, physics_text
from visualCaseGen.specs.variables import NEW, NONE

#: The grid variables of a grid long name, by CIME's keys, in the order of the long name. The
#: integrated assessment model (z) has no variable.
GRID_KEYS = (("a", "ATM_GRID"), ("l", "LND_GRID"), ("oi", "OCN_GRID"), ("r", "ROF_GRID"),
             ("g", "GLC_GRID"), ("w", "WAV_GRID"), ("z", None), ("m", "MASK_GRID"))

#: The grid variables of a custom grid, by the names of the derived grids.
CUSTOM_GRIDS = MappingProxyType({
    "CUSTOM_ATM_GRID": "ATM_GRID", "CUSTOM_LND_GRID": "LND_GRID", "CUSTOM_OCN_GRID": "OCN_GRID",
    "CUSTOM_ROF_GRID": "ROF_GRID", "CUSTOM_GLC_GRID": "GLC_GRID", "CUSTOM_WAV_GRID": "WAV_GRID"})

#: The tooltips of the options of the variables whose options are fixed.
FIXED_TOOLTIPS = MappingProxyType({
    "COMPSET_MODE": MappingProxyType({
        "Standard": "Select from a list of predefined compsets",
        "Custom": "Construct a custom compset"}),
    "SUPPORT_LEVEL": MappingProxyType({
        "All": "All standard compsets",
        "Supported": "Standard compsets that are scientifically supported, i.e., validated"}),
    "INITTIME": MappingProxyType({
        "1850": "Pre-industrial", "2000": "Present day", "HIST": "Historical"}),
    "GRID_MODE": MappingProxyType({
        "Standard": "Select from a list of predefined grids",
        "Custom": "Construct a custom grid"}),
    "OCN_GRID_MODE": MappingProxyType({
        "Standard": "Select from a list of existing MOM6 grids",
        "Create New": "Construct a new custom MOM6 grid"}),
    "OCN_GRID_EXTENT": MappingProxyType({
        "Global": "Global ocean grid", "Regional": "Regional ocean grid"}),
    "OCN_CYCLIC_X": MappingProxyType({
        True: "Cyclic in x-direction", False: "Non-cyclic in x-direction"}),
    "OCN_IC_MODE": MappingProxyType({
        "Simple": "This corresponds to the MOM6 TS_CONFIG=fit and FIT_SALINITY=True "
                  "configuration, where the surface temperature is set to a constant reference "
                  "value and salinity is fit accordingly. This is rather a simple configuration "
                  "and users are encouraged to further modify the initial conditions in the "
                  "user_nl_mom6 file once the case is created.",
        "From File": "With this option, the initial temperature and salinity fields are read "
                     "from a file."}),
    "LND_GRID_MODE": MappingProxyType({
        "Standard": "Pick a standard land grid", "Modified": "Modify an existing land grid"}),
    "WAV_GRID_MODE": MappingProxyType({
        "Custom Ocean Grid": "Use the newly created custom ocean grid as the wave grid.",
        "Standard": "Pick an existing (standard) wave grid."}),
})

#: CIME's grid name of the domains of each grid variable that a custom grid chooses.
_DOMAINS = MappingProxyType({"ATM_GRID": "atm", "LND_GRID": "lnd", "OCN_GRID": "ocnice",
                             "ROF_GRID": "rof", "GLC_GRID": "glc", "WAV_GRID": "wav"})


def compset_long_name(session, catalog):
    """Return the compset long name, or None while it is not known.

    For a standard compset, this is the long name in CIME's catalog. For a custom compset, it is
    the start time, then for each class its physics and its options, each after "%", in the
    order of the option variable's values. The option "(none)" adds nothing, and so does an
    option variable that has no value yet. The name is known once the start time and every
    physics have values.

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    catalog : Catalog
        CIME's catalogs.
    """
    configuration = session.configuration
    mode = configuration.get("COMPSET_MODE")
    if mode == "Standard":
        alias = configuration.get("COMPSET_ALIAS")
        return next((s.lname for s in catalog.compsets if s.alias == alias), None)
    if mode != "Custom":
        return None
    names = ["INITTIME"] + [f"COMP_{c}_PHYS" for c in CLASSES]
    if any(name not in configuration for name in names):
        return None
    return "_".join([configuration["INITTIME"]] + [
        physics_text(configuration[f"COMP_{c}_PHYS"]) + options_text(session, c)
        for c in CLASSES])


def options_text(session, c):
    """Return the options of class c as in a compset long name: each after "%", in the order
    of the option variable's values, e.g., "%SP". The option "(none)" adds nothing, and so
    does an option variable that has no value yet.

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    c : str
        A component class, e.g., "OCN".
    """
    chosen = session.configuration.get(f"COMP_{c}_OPTION", frozenset())
    variable = session.spec.variable(f"COMP_{c}_OPTION")
    return "".join("%" + o for o in variable.values if o in chosen and o != NONE)


def grid_long_name(session, catalog):
    """Return the grid long name that CIME resolves for the grid, or None while it is not known.

    The grids are the values of the grid variables, from the configuration or implied by it,
    with the name of a new ocean grid in place of "(new)". The grid of the integrated assessment
    model has no variable: the default-grid rules give it, and with a standard resolution the
    resolution's own grid replaces it unless a rule gives "null", as CIME resolves it.

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    catalog : Catalog
        CIME's catalogs.
    """
    lname = compset_long_name(session, catalog)
    if lname is None:
        return None
    grids = _grids(session, [name for _, name in GRID_KEYS if name is not None])
    if grids is None:
        return None
    explicit = None
    if session.configuration.get("GRID_MODE") == "Standard":
        entry = _used_entry(catalog, session.configuration.get("GRID"), lname)
        explicit = entry.grids.get("iac") if entry is not None else None
    grids["z"] = _rules_grid(catalog, "iac", lname, explicit)
    return "_".join(f"{key}%{grids[name] if name else grids['z']}" for key, name in GRID_KEYS)


def custom_grid(session, name):
    """Return a grid of a custom grid by its derived name, e.g., CUSTOM_OCN_GRID, or None.

    The grid is the value of its grid variable, with the name of a new ocean grid in place of
    "(new)". It is None without a custom grid, and while the variable has no value.

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    name : str
        One of the names of CUSTOM_GRIDS.
    """
    configuration = session.configuration
    if configuration.get("GRID_MODE") != "Custom":
        return None
    value = configuration.get(CUSTOM_GRIDS[name])
    return configuration.get("CUSTOM_OCN_GRID_NAME") if value == NEW else value


class Names(Mapping):
    """The derived names of a session, as a read-only mapping.

    The keys are COMPSET_LNAME, the compset long name, and the names of the grids of a custom
    grid, e.g., CUSTOM_OCN_GRID. A value is None while it is not known. Each lookup computes
    the value from the session, so the mapping always agrees with the session.

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    catalog : Catalog
        CIME's catalogs.
    """

    def __init__(self, session, catalog):
        self._session, self._catalog = session, catalog

    def __getitem__(self, name):
        if name == "COMPSET_LNAME":
            return compset_long_name(self._session, self._catalog)
        if name in CUSTOM_GRIDS:
            return custom_grid(self._session, name)
        raise KeyError(name)

    def __iter__(self):
        return iter(("COMPSET_LNAME", *CUSTOM_GRIDS))

    def __len__(self):
        return 1 + len(CUSTOM_GRIDS)


def names(session, catalog):
    """Return the derived names of a session, as a read-only mapping (see Names).

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    catalog : Catalog
        CIME's catalogs.
    """
    return Names(session, catalog)


def tooltips(session, catalog, name):
    """Return the tooltips of the options of a variable, by option. An option without a
    description has no tooltip.

    The description of an option of a component may depend on the physics, so the physics in
    the configuration is used when it has a value.

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    catalog : Catalog
        CIME's catalogs.
    name : str
        The name of the variable.
    """
    if name in FIXED_TOOLTIPS:
        return dict(FIXED_TOOLTIPS[name])
    cime = catalog.cime
    if name == "COMPSET_ALIAS":
        return {s.alias: cime.long_compset_desc(cime.compsets[s.alias])
                for s in catalog.compsets if s.alias in cime.compsets}
    if name == "GRID":
        result = {}
        for resolution in cime.resolutions:
            result.setdefault(resolution.alias, resolution.desc)
        return result
    match = re.fullmatch(r"COMP_([A-Z]+)_(PHYS|OPTION)", name)
    if match and match.group(1) in CLASSES:
        c, part = match.groups()
        if part == "PHYS":
            return {p: d for m in catalog.models[c]
                    for p, d in zip(cime.comp_phys.get(m, []), cime.comp_phys_desc.get(m, []))}
        physics = session.configuration.get(f"COMP_{c}_PHYS")
        order = [physics] if physics is not None else []
        order += [p for m in catalog.models[c] for p in cime.comp_phys.get(m, [])]
        result = {NONE: "no modifiers"}
        for p in order:
            for o, d in zip(cime.comp_options.get(p, []), cime.comp_options_desc.get(p, [])):
                result.setdefault(o, d)
        return result
    if name in _DOMAINS:
        result = {NEW: "The new ocean grid made in this session."} if name == "OCN_GRID" else {}
        for grid in (_DOMAINS[name], "atm"):
            for domain, d in catalog.domains[grid].items():
                result.setdefault(domain, d.desc)
        return result
    return {}


def _grids(session, variables):
    """Return the values of grid variables, from the configuration or implied by it, with the
    name of a new ocean grid in place of "(new)", or None if one has no value."""
    configuration = session.configuration
    values = {n: configuration[n] for n in variables if n in configuration}
    missing = [n for n in variables if n not in values]
    if missing:
        values.update(session.implied(missing))
    if len(values) < len(variables):
        return None
    if NEW in values.values():
        name = configuration.get("CUSTOM_OCN_GRID_NAME")
        if name is None:
            return None
        values = {n: name if value == NEW else value for n, value in values.items()}
    return values


def _used_entry(catalog, alias, lname):
    """Return the resolution entry that CIME uses for an alias and a compset, i.e., the first
    entry of the alias that is compatible with the compset, or None."""
    for entry, _ in catalog.all_entries:
        if entry.alias != alias:
            continue
        if entry.compset and not re.search(entry.compset, lname):
            continue
        if entry.not_compset and re.search(entry.not_compset, lname):
            continue
        return entry
    return None


def _rules_grid(catalog, grid, lname, explicit):
    """Return the grid that CIME resolves from the default-grid rules of one of its grid names
    and an explicit grid or None: the last rule that matches the compset gives a value, the
    explicit grid replaces it unless that value is "null", and no value is "null"."""
    value = None
    for name, regex, rule_value in catalog.defaults:
        if name == grid and (not regex or re.search(regex, lname)):
            value = rule_value
    if explicit is not None and value != NULL:
        return explicit
    return value if value is not None else NULL
