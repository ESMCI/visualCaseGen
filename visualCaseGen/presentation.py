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
                                       PATH, TEXT, Category, Diagram, FieldSpec, Node,
                                       Presentation, Preset, Segment)
from visualCaseGen import derived, pipeline
from visualCaseGen.configuration import SessionConfig
from visualCaseGen.specs.cime_catalog import CLASSES, physics_text
from visualCaseGen.specs.variables import (FILTER_ANY, FILTER_NONE, NEW, NONE, is_dead,
                                           model_kind)
from visualCaseGen.tools import clm_modifiers

#: How each variable is shown, by name.
FIELDS = MappingProxyType({
    "COMPSET_MODE": FieldSpec(BUTTONS, "Configuration mode"),
    "SUPPORT_LEVEL": FieldSpec(BUTTONS, "Support level"),
    **{f"COMP_{c}_FILTER": FieldSpec(BUTTONS, "models", group=c, others_label="Wildcard")
       for c in CLASSES},
    "COMPSET_ALIAS": FieldSpec(OPTION_TABLE, "Compset"),
    "INITTIME": FieldSpec(DROPDOWN, "Initialization time"),
    **{f"COMP_{c}": FieldSpec(BUTTONS, "model", group=c) for c in CLASSES},
    **{f"COMP_{c}_PHYS": FieldSpec(BUTTONS, "physics", group=c) for c in CLASSES},
    **{f"COMP_{c}_OPTION": FieldSpec(CHECKBOX_LIST, "options", group=c) for c in CLASSES},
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

#: The kinds of models, as the CESM tutorial describes them, with the link of each kind to the
#: coupler in the diagram of a compset. Their order sets their strengths in the diagram: active
#: solid, data a light tint, stub an outline.
KINDS = (
    Category("active", "Active", "Evolves in time and exchanges information both ways with "
             "the coupler.", "both"),
    Category("data", "Data", "Reads prescribed data and sends it on, but does not evolve.",
             "in"),
    Category("stub", "Stub", "A placeholder that fills the slot and exchanges nothing.",
             "none"))

#: The place of each class's box around the coupler (see screen.Node): x to the right and y up,
#: in shares of the farthest a box can be. The classes are in the order of the CESM tutorial,
#: clockwise from the top: the atmosphere above, then the land, its rivers and ice sheets, the
#: waves, the ocean and its sea ice. Land and sea ice sit lower than on a ring, beside the
#: atmosphere, and the river and ocean close to the coupler's sides.
PLACES = MappingProxyType({
    "ATM": (0.0, 1.0), "LND": (0.833, 0.48), "ROF": (0.878, -0.223), "GLC": (0.487, -0.901),
    "WAV": (-0.487, -0.901), "OCN": (-0.878, -0.223), "ICE": (-0.833, 0.48)})

#: The title of each component class.
CLASS_TITLES = MappingProxyType({
    "ATM": "Atmosphere", "LND": "Land", "ICE": "Sea ice", "OCN": "Ocean", "ROF": "River",
    "GLC": "Land ice", "WAV": "Waves"})

#: The full names of the active models, for their descriptions. A test of the kernel GUI checks
#: that each is a model of CIME's catalog.
MODEL_NAMES = MappingProxyType({
    "cam": "Community Atmosphere Model (CAM)",
    "clm": "Community Land Model (CLM)",
    "cice": "CICE sea ice model",
    "mom": "Modular Ocean Model, version 6 (MOM6)",
    "rtm": "River Transport Model (RTM)",
    "mosart": "Model for Scale Adaptive River Transport (MOSART)",
    "mizuroute": "mizuRoute river routing model",
    "cism": "Community Ice Sheet Model (CISM)",
    "ww3": "WAVEWATCH III wave model",
})

#: The stages that show the diagram of the compset, with what each one chooses for a class.
DIAGRAM_STAGES = MappingProxyType({
    "ModelsToInclude": "models to include", "Components": "model",
    "ComponentPhysics": "physics", "ComponentOptions": "options"})

#: The compsets whose models a custom compset can start from, with a label for each; the
#: models come from CIME's catalog. A compset missing from the catalog is left out.
PRESETS = (
    ("B1850C_LTso", "Fully coupled"),
    ("F2000climo", "Atmosphere and land"),
    ("QPC6", "Aquaplanet"),
    ("I2000Clm60Sp", "Land only"),
    ("C_JRA", "Ocean only"),
    ("G_JRA", "Ocean and sea ice"),
    ("GW_JRA", "Ocean, sea ice and waves"),
)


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
        """Hide the dead models, e.g., xatm, which CESM uses to test the coupling; the physics
        of the models other than the chosen one, e.g., DATM for cam; and the options of the
        physics other than the chosen one."""
        c = next((c for c in CLASSES if name in (f"COMP_{c}", f"COMP_{c}_PHYS",
                                                 f"COMP_{c}_OPTION")), None)
        if c is None:
            return frozenset()
        configuration = session.configuration
        values = frozenset(session.spec.variable(name).values)
        model, physics = configuration.get(f"COMP_{c}"), configuration.get(f"COMP_{c}_PHYS")
        if name == f"COMP_{c}":
            return frozenset(m for m in values if is_dead(m))
        if name == f"COMP_{c}_PHYS" and model is not None:
            return values - frozenset(self.catalog.physics[model])
        if name == f"COMP_{c}_OPTION" and physics is not None:
            # Also the options that only compsets use, e.g., LCPL of DLND
            listed = (self.catalog.options[physics]
                      + self.catalog.catalog_only_options.get(physics, []))
            return values - frozenset(listed) - {NONE}
        return frozenset()

    def categories(self):
        return KINDS

    def option_categories(self, session, name):
        """Return the kind of each model, and of each physics, by its model's kind. The
        filter "none" keeps the compsets with a stub, so it is with the stubs; "any" has no
        kind."""
        for c in CLASSES:
            if name == f"COMP_{c}_FILTER":
                return {m: self._filter_kind(c, m) for m in session.spec.variable(name).values
                        if self._filter_kind(c, m)}
            if name == f"COMP_{c}":
                return {m: model_kind(c, m) for m in session.spec.variable(name).values
                        if m in self.catalog.models[c]}
            if name == f"COMP_{c}_PHYS":
                return {p: model_kind(c, m) for m in self.catalog.models[c]
                        for p in self.catalog.physics[m]}
        return {}

    def diagram(self, session, stage):
        """Return the diagram of the compset in the stages of a custom compset: CESM's coupler
        with one node per component class, in the color of the model's kind. A node's first
        line is the class with what is chosen for it already, e.g., "Ocean: mom", and its
        second line the choice of the stage: the model, its physics or its options. The
        caption is the compset long name so far, once a model is chosen. There is no key of
        the kinds: the cards of the data models and stubs say what they are."""
        if stage not in DIAGRAM_STAGES:
            return None
        configuration = session.configuration
        nodes = []
        for c in PLACES:
            model = configuration.get(f"COMP_{c}")
            physics = configuration.get(f"COMP_{c}_PHYS")
            # Once the model is known, its kind colors the node and draws its link
            kind = model_kind(c, model) if model else ""
            title = line = CLASS_TITLES[c]
            if stage == "ModelsToInclude":
                value = configuration.get(f"COMP_{c}_FILTER") or ""
                kind = self._filter_kind(c, value)
            elif stage == "Components":
                value = model or ""
            elif stage == "ComponentPhysics":
                value, line = physics or "", f"{title}: {model}"
            else:
                value, line = self._options_text(session, c), f"{title}: {physics}"
            what = DIAGRAM_STAGES[stage]
            about = (f"{model}, {self._model_text(c, model).rstrip('.')}" if model else
                     "not chosen")
            nodes.append(Node(c, line, value, kind,
                              hint=f"{title} ({c}): {about}. Click to choose its {what}.",
                              prompt=f"Choose the {title.lower()} {what}:", place=PLACES[c]))
        if stage == "ModelsToInclude":
            # The filters only narrow the list of standard compsets, so there is no name yet
            return Diagram("CESM", tuple(nodes), "coupler")
        # The name tells little until a model is chosen
        caption = (self._long_name_segments(session) if any(
            f"COMP_{c}" in configuration for c in CLASSES) else ())
        return Diagram("CESM", tuple(nodes), "coupler", "Compset long name", caption)

    def presets(self, session, stage):
        """Offer the models of a few common compsets as the start of a custom compset, while
        no model is chosen; Clear brings them back."""
        if stage != "Components" or any(f"COMP_{c}" in session.configuration for c in CLASSES):
            return ()
        compsets = {s.alias: s for s in self.catalog.compsets}
        result = []
        for alias, label in PRESETS:
            if alias in compsets:
                models = compsets[alias].components
                result.append(Preset(alias, label, f"The models of {alias}: "
                                     f"{compsets[alias].lname}",
                                     tuple((f"COMP_{c}", models[c][0]) for c in CLASSES)))
        return tuple(result)

    def _filter_kind(self, c, value):
        """Return the kind of a value of class c's filter: "stub" for "none", the kind of a
        model, or "" for "any" and for no value."""
        if value == FILTER_NONE:
            return "stub"
        return model_kind(c, value) if value in self.catalog.models[c] else ""

    def _model_text(self, c, model):
        """Return the description of a model of class c."""
        kind, title = model_kind(c, model), CLASS_TITLES[c].lower()
        if kind == "data":
            return f"Data {title}: reads prescribed data and sends it on; it does not evolve."
        if kind == "stub":
            return f"Stub {title}: a placeholder that exchanges nothing."
        return MODEL_NAMES.get(model, "")

    def _options_text(self, session, c):
        """Return the options of class c as in the compset long name, e.g., "%SP", "(none)"
        for no options, as their list shows it, or "" without a value."""
        if f"COMP_{c}_OPTION" not in session.configuration:
            return ""
        return derived.options_text(session, c) or NONE

    def _long_name_segments(self, session):
        """Return the compset long name so far, as segments: the initialization time, then
        each class's physics and options, from the configuration alone. A class whose model is
        set but not its physics is the model in capitals and "?", e.g., "MOM?", and a class
        without a model its name and "?"."""
        configuration = session.configuration
        time = configuration.get("INITTIME")
        segments = [Segment(time or "TIME?", unset=time is None)]
        for c in CLASSES:
            model = configuration.get(f"COMP_{c}")
            physics = configuration.get(f"COMP_{c}_PHYS")
            segments.append(Segment("_"))
            if model is None:
                segments.append(Segment(f"{c}?", unset=True))
                continue
            text = (physics_text(physics) + derived.options_text(session, c) if physics
                    else f"{model.upper()}?")
            segments.append(Segment(text, model_kind(c, model), unset=physics is None))
        return tuple(segments)

    def stage_text(self, session, stage):
        return pipeline.stage_text(session, stage)

    def heading(self, stage):
        return pipeline.HEADINGS.get(stage)

    def descriptions(self, session, name):
        for c in CLASSES:
            if name in (f"COMP_{c}", f"COMP_{c}_FILTER"):
                result = {m: self._model_text(c, m) for m in self.catalog.models[c]
                          if not is_dead(m)}
                if name == f"COMP_{c}_FILTER":
                    result[FILTER_ANY] = "Any model: does not narrow the list."
                    result[FILTER_NONE] = f"Compsets with a stub {CLASS_TITLES[c].lower()}."
                return result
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
