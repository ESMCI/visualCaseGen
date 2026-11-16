"""How visualCaseGen shows the CESM configuration: one row per variable with its kind of field,
label and hint, and the stage texts, branch headings, option descriptions, summaries and
suggestions that the frontends ask for (see ProConPy.frontends.screen).

The stage titles and descriptions come from pipeline, the descriptions of options from
derived.tooltips. A suggestion is a value that a field offers while its variable has none,
found from earlier choices and CESM's input data: the default inputs of the CLM tools (see
tools.clm_modifiers).
"""

import dataclasses
import os
from pathlib import Path
from types import MappingProxyType

from ProConPy.frontends.screen import (BUTTONS, CHECKBOX_LIST, DROPDOWN, NUMBER, OPTION_TABLE,
                                       PATH, TEXT, FieldSpec, Presentation)
from visualCaseGen import derived, pipeline
from visualCaseGen.configuration import SessionConfig
from visualCaseGen.specs.cime_catalog import CLASSES
from visualCaseGen.specs.variables import NEW, is_dead
from visualCaseGen.tools import clm_modifiers

#: How each variable is shown, by name.
FIELDS = MappingProxyType({
    "COMPSET_MODE": FieldSpec(BUTTONS, "Configuration mode"),
    "SUPPORT_LEVEL": FieldSpec(BUTTONS, "Support level"),
    **{f"COMP_{c}_FILTER": FieldSpec(BUTTONS, "models", group=c) for c in CLASSES},
    "COMPSET_ALIAS": FieldSpec(OPTION_TABLE, "Compset"),
    "INITTIME": FieldSpec(DROPDOWN, "Initialization time"),
    **{f"COMP_{c}": FieldSpec(BUTTONS, "model", group=c) for c in CLASSES},
    **{f"COMP_{c}_PHYS": FieldSpec(BUTTONS, "physics", group=c) for c in CLASSES},
    **{f"COMP_{c}_OPTION": FieldSpec(CHECKBOX_LIST, f"{c} options", group=c)
       for c in CLASSES},
    "GRID_MODE": FieldSpec(BUTTONS, "Grid mode"),
    "GRID": FieldSpec(OPTION_TABLE, "Resolution"),
    "CUSTOM_GRID_PATH": FieldSpec(PATH, "Custom grid directory",
                                  "A new folder, whose name is the grid's name:", path="new"),
    "ATM_GRID": FieldSpec(OPTION_TABLE, "Atmosphere grid"),
    "OCN_GRID_MODE": FieldSpec(BUTTONS, "Ocean grid mode"),
    "OCN_GRID": FieldSpec(OPTION_TABLE, "Ocean grid"),
    "OCN_GRID_EXTENT": FieldSpec(BUTTONS, "Grid extent"),
    "OCN_CYCLIC_X": FieldSpec(BUTTONS, "Zonally reentrant"),
    "OCN_NX": FieldSpec(NUMBER, "Number of cells in x"),
    "OCN_NY": FieldSpec(NUMBER, "Number of cells in y"),
    "OCN_LENX": FieldSpec(NUMBER, "Grid length in x", "degrees"),
    "OCN_LENY": FieldSpec(NUMBER, "Grid length in y", "degrees"),
    "CUSTOM_OCN_GRID_NAME": FieldSpec(TEXT, "Name of the new ocean grid", "one word"),
    "OCN_IC_MODE": FieldSpec(BUTTONS, "Initial conditions"),
    "T_REF": FieldSpec(NUMBER, "Reference temperature", "degrees Celsius"),
    "TEMP_SALT_Z_INIT_FILE": FieldSpec(PATH, "Temperature and salinity file",
                                       "An existing netCDF file:", path="existing",
                                       pattern="*.nc"),
    "IC_PTEMP_NAME": FieldSpec(TEXT, "Potential temperature variable in the file"),
    "IC_SALT_NAME": FieldSpec(TEXT, "Salinity variable in the file"),
    "LND_GRID_MODE": FieldSpec(BUTTONS, "Land grid mode"),
    "LND_GRID": FieldSpec(OPTION_TABLE, "Land grid"),
    "INPUT_MASK_MESH": FieldSpec(PATH, "Land mesh file", "The coordinates of the land domain:",
                                 path="existing", pattern="*.nc"),
    "LAND_MASK": FieldSpec(PATH, "Land mask file", "Made beforehand, with the final land mask:",
                           path="existing", pattern="*.nc"),
    "LAT_VAR_NAME": FieldSpec(TEXT, "Latitude variable"),
    "LON_VAR_NAME": FieldSpec(TEXT, "Longitude variable"),
    "LAT_DIM_NAME": FieldSpec(TEXT, "Latitude dimension"),
    "LON_DIM_NAME": FieldSpec(TEXT, "Longitude dimension"),
    "INPUT_FSURDAT": FieldSpec(PATH, "Surface data file (fsurdat)", "An existing fsurdat file:",
                               path="existing", pattern="*.nc"),
    "FSURDAT_AREA_SPEC": FieldSpec(TEXT, "Area to modify",
                                   "coords:S,N,W,E or mask_file:<path of a land mask>"),
    "FSURDAT_IDEALIZED": FieldSpec(BUTTONS, "Idealized surface data"),
    "LND_DOM_PFT": FieldSpec(NUMBER, "Dominant plant or crop functional type"),
    "LND_SOIL_COLOR": FieldSpec(NUMBER, "Soil color", "0 to 20"),
    "LND_STD_ELEV": FieldSpec(NUMBER, "Standard deviation of elevation"),
    "LND_MAX_SAT_AREA": FieldSpec(NUMBER, "Maximum fraction of saturated area"),
    "LND_INCLUDE_NONVEG": FieldSpec(BUTTONS, "Include non-vegetation land units"),
    "ROF_GRID": FieldSpec(OPTION_TABLE, "Runoff grid"),
    "GLC_GRID": FieldSpec(OPTION_TABLE, "Glacier grid"),
    "WAV_GRID_MODE": FieldSpec(BUTTONS, "Wave grid mode"),
    "WAV_GRID": FieldSpec(OPTION_TABLE, "Wave grid"),
    "CASEROOT": FieldSpec(PATH, "Case directory", "A new folder, whose name is the case's name:",
                          path="new"),
    "MACHINE": FieldSpec(DROPDOWN, "Machine"),
})

#: The variables whose options can be the new ocean grid.
_NEW_GRID_VARIABLES = ("OCN_GRID", "ICE_GRID", "MASK_GRID", "WAV_GRID")


class CesmPresentation(Presentation):
    """The presentation of the CESM configuration (see the module's description)."""

    def __init__(self, catalog, tools=None):
        """Create the presentation.

        Parameters
        ----------
        catalog : Catalog
            CIME's catalogs.
        tools : dict of str to Tool, optional
            The tools by stage, for the summaries of their stages.
        """
        self.catalog, self.tools = catalog, tools or {}

    def field(self, session, name):
        spec = FIELDS.get(name, FieldSpec())
        if name in ("CASEROOT", "CUSTOM_GRID_PATH"):
            # The explorer starts in CIME's output folder, as the case directory would
            return dataclasses.replace(spec, folder=self.output_root())
        return spec

    def output_root(self):
        """Return the folder in which new cases and grids are made by default: CIME's output
        folder, or the folder above the CESM checkout."""
        cime = self.catalog.cime
        if cime.cime_output_root is not None and os.path.isdir(cime.cime_output_root):
            return cime.cime_output_root
        return str(Path(cime.cimeroot).parent.parent)

    def hidden(self, session, name):
        """Hide the dead models, e.g., xatm, which CESM uses to test the coupling."""
        if name in {f"COMP_{c}" for c in CLASSES}:
            return frozenset(m for m in session.spec.variable(name).values if is_dead(m))
        return frozenset()

    def stage_text(self, session, stage):
        return pipeline.stage_text(session, stage)

    def heading(self, stage):
        return pipeline.HEADINGS.get(stage)

    def descriptions(self, session, name):
        result = derived.tooltips(session, self.catalog, name)
        if name in _NEW_GRID_VARIABLES:
            typed = session.configuration.get("CUSTOM_OCN_GRID_NAME")
            result[NEW] = (f"The new ocean grid {typed}." if typed else
                           "The new ocean grid made in this session.")
        return result

    def summary(self, session, stage):
        configuration = session.configuration
        if stage == "StandardCompset":
            alias = configuration.get("COMPSET_ALIAS")
            return f"{alias}: {derived.compset_long_name(session, self.catalog)}"
        if stage in ("ComponentPhysics", "ComponentOptions"):
            return derived.compset_long_name(session, self.catalog)
        if stage in ("NewOceanGrid", "OceanGrid") and configuration.get("OCN_GRID") == NEW:
            values = [str(configuration.get(n)) for n in (
                "OCN_GRID_EXTENT", "OCN_NX", "OCN_NY", "OCN_LENX", "OCN_LENY")]
            return f"{configuration.get('CUSTOM_OCN_GRID_NAME')}: " + ", ".join(values)
        if stage == "RunoffToOceanMapping":
            tool = self.tools.get(stage)
            status = (tool.provides().get("ROF_OCN_MAPPING_STATUS") if tool else None) or ""
            return {"Standard": "standard map", "skip": "no map"}.get(
                status, "new map" if status else "confirmed")
        if stage == "WaveInputFiles":
            return "WW3 input files written"
        return None

    def suggestions(self, session, stage):
        config, cime = SessionConfig(session, self.catalog), self.catalog.cime
        if stage == "MeshMaskModifier":
            return {"INPUT_MASK_MESH": clm_modifiers.default_mask_mesh(config, cime)}
        if stage == "Fsurdat":
            return {"INPUT_FSURDAT": clm_modifiers.default_fsurdat(config, cime),
                    "FSURDAT_AREA_SPEC": clm_modifiers.default_area_spec(config)}
        return {}

    def complete_text(self, session):
        return ("All stages are complete. Start over clears all choices, to begin a new "
                "configuration. Alternatively, return to an earlier stage to create a new "
                "version of this case, with changes from that stage onwards.")
