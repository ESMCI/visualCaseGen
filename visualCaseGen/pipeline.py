"""The CESM pipeline, i.e., the order in which visualCaseGen asks about the variables.

The pipeline consists of three parts:
 - the component set: a compset from the catalog (standard), or one made of models, physics and
   options (custom).
 - the grid: a resolution from the catalog (standard), or a custom grid made of component grids,
   possibly with a new ocean grid and a modified land grid.
 - the launch: the case directory and the machine.
Each question is asked in one stage. The variables of a standard compset, e.g., COMP_OCN, are
those of the custom compset stages, which are then skipped, so they get the values that the
catalog implies. The same holds for the component grids of a standard resolution.

The stages that run an external tool, e.g., the one that makes a new ocean grid, wait for the
user to confirm them (require-confirm). Two of them, the mesh mask modifier and the launch, get
their defaults, e.g., the machine, when they become active (auto-defaults). The stages whose
variables the earlier choices may determine, e.g., the ocean grid of a data ocean, are skipped
when they do (skip-if-implied).
"""

from types import MappingProxyType

from ProConPy.kernel.spec import Choice, Stage, When
from visualCaseGen.specs.cime_catalog import CLASSES

#: The policy of the stages that wait for a confirmation.
CONFIRM = frozenset({"require-confirm"})

#: The policy of the stages that wait for a confirmation and get their defaults when they
#: become active.
AUTO_CONFIRM = frozenset({"require-confirm", "auto-defaults"})

#: The policy of the stages that the earlier choices may determine.
SKIP = frozenset({"skip-if-implied"})


def pipeline(variables):
    """Return the CESM pipeline, as a tuple of Stage, When and Choice nodes.

    Parameters
    ----------
    variables : dict of str to Var
        The variables, by name, for the guards.
    """
    v = variables

    def each(suffix):
        return [f"COMP_{c}{suffix}" for c in CLASSES]

    standard_compset = When(v["COMPSET_MODE"] == "Standard", [
        Stage("SupportLevel", ["SUPPORT_LEVEL"]),
        When(v["SUPPORT_LEVEL"] == "All", [Stage("ModelsToInclude", each("_FILTER"))]),
        Stage("StandardCompset", ["COMPSET_ALIAS"]),
    ])
    custom_compset = When(v["COMPSET_MODE"] == "Custom", [
        Stage("TimePeriod", ["INITTIME"]),
        Stage("Components", each("")),
        Stage("ComponentPhysics", each("_PHYS"), SKIP),
        Stage("ComponentOptions", each("_OPTION"), SKIP),
    ])
    new_ocean_grid = When(v["OCN_GRID_MODE"] != "Standard", [
        Stage("NewOceanGrid", ["OCN_GRID_EXTENT", "OCN_CYCLIC_X", "OCN_NX", "OCN_NY",
                               "OCN_LENX", "OCN_LENY", "CUSTOM_OCN_GRID_NAME"], CONFIRM),
        Stage("OceanInitialConditions", ["OCN_IC_MODE"]),
        Choice([
            When(v["OCN_IC_MODE"] == "Simple", [Stage("SimpleIC", ["T_REF"])]),
            When(v["OCN_IC_MODE"] == "From File", [
                Stage("FileIC", ["TEMP_SALT_Z_INIT_FILE", "IC_PTEMP_NAME", "IC_SALT_NAME"])]),
        ]),
    ])
    land_grid = When(v["COMP_LND"] == "clm", [
        Stage("LandGridMode", ["LND_GRID_MODE"]),
        Stage("LandGrid", ["LND_GRID"], SKIP),
        When(v["LND_GRID_MODE"] == "Modified", [
            When(v["COMP_OCN"] != "mom", [
                Stage("MeshMaskModifier", ["INPUT_MASK_MESH", "LAND_MASK", "LAT_VAR_NAME",
                                           "LON_VAR_NAME", "LAT_DIM_NAME", "LON_DIM_NAME"],
                      AUTO_CONFIRM)]),
            Stage("Fsurdat", ["INPUT_FSURDAT", "FSURDAT_AREA_SPEC", "FSURDAT_IDEALIZED",
                              "LND_DOM_PFT", "LND_SOIL_COLOR", "LND_STD_ELEV",
                              "LND_MAX_SAT_AREA", "LND_INCLUDE_NONVEG"], CONFIRM),
        ]),
    ])
    runoff_grid = When(v["COMP_ROF"] != "srof", [
        Stage("RunoffGrid", ["ROF_GRID"], SKIP),
        When(v["COMP_OCN"] == "mom", [Stage("RunoffToOceanMapping", [], CONFIRM)]),
    ])
    glacier_grid = When(v["COMP_GLC"] != "sglc", [Stage("GlacierGrid", ["GLC_GRID"], SKIP)])
    wave_grid = When(v["COMP_WAV"] != "swav", [
        Stage("WaveGridMode", ["WAV_GRID_MODE"], SKIP),
        Choice([
            When(v["WAV_GRID_MODE"] == "Standard", [Stage("WaveGrid", ["WAV_GRID"], SKIP)]),
            When(v["WAV_GRID_MODE"] == "Custom Ocean Grid", [
                Stage("WaveInputFiles", [], CONFIRM)]),
        ]),
    ])
    custom_grid = When(v["GRID_MODE"] == "Custom", [
        Stage("CustomGridPath", ["CUSTOM_GRID_PATH"]),
        Stage("AtmosphereGrid", ["ATM_GRID"], SKIP),
        Stage("OceanGridMode", ["OCN_GRID_MODE"], SKIP),
        Choice([
            When(v["OCN_GRID_MODE"] == "Standard", [Stage("OceanGrid", ["OCN_GRID"], SKIP)]),
            new_ocean_grid,
        ]),
        land_grid,
        runoff_grid,
        glacier_grid,
        wave_grid,
    ])
    return (
        Stage("ComponentSet", ["COMPSET_MODE"]),
        Choice([standard_compset, custom_compset]),
        Stage("Grid", ["GRID_MODE"]),
        Choice([When(v["GRID_MODE"] == "Standard", [Stage("StandardGrid", ["GRID"])]),
                custom_grid]),
        Stage("Launch", ["CASEROOT", "MACHINE"], AUTO_CONFIRM),
    )


#: The title of each stage.
TITLES = MappingProxyType({
    "ComponentSet": "1. Component Set",
    "SupportLevel": "Support Level",
    "ModelsToInclude": "Models to Include",
    "StandardCompset": "Standard Compsets",
    "TimePeriod": "Time Period",
    "Components": "Components",
    "ComponentPhysics": "Component Physics",
    "ComponentOptions": "Component Options",
    "Grid": "2. Grid",
    "StandardGrid": "Standard Grid",
    "CustomGridPath": "Custom Grid",
    "AtmosphereGrid": "Atmosphere Grid",
    "OceanGridMode": "Ocean Grid Mode",
    "OceanGrid": "Ocean Grid",
    "NewOceanGrid": "Custom Ocean Grid",
    "OceanInitialConditions": "New Ocean Grid Initial Conditions",
    "SimpleIC": "Simple Initial Conditions",
    "FileIC": "Initial Conditions from File",
    "LandGridMode": "Land Grid Mode",
    "LandGrid": "Land Grid",
    "MeshMaskModifier": "Mesh Mask Modifier",
    "Fsurdat": "fsurdat",
    "RunoffGrid": "Runoff Grid",
    "RunoffToOceanMapping": "Runoff to Ocean Mapping",
    "GlacierGrid": "Glacier Grid",
    "WaveGridMode": "Wave Grid Mode",
    "WaveGrid": "Wave Grid",
    "WaveInputFiles": "Wave Input Files",
    "Launch": "3. Launch",
})


#: The description of each stage.
DESCRIPTIONS = MappingProxyType({
    "ComponentSet": (
        "The first step of creating a CESM experiment is to choose a compset, i.e., a component "
        "set. The first choice is between a standard compset and a custom compset. If you choose "
        "to pick a standard compset, you will be prompted to select from a list of compsets "
        "already defined within CESM. If you choose to build a custom compset, you will be "
        "prompted to mix and match individual models and their options."),
    "SupportLevel": (
        "When selecting a standard compset, you have the option to choose from all standard "
        "compsets or only those that are scientifically supported, i.e., validated by the CESM "
        "developers. The former options is useful for testing and development. The latter "
        "option is recommended for production runs."),
    "ModelsToInclude": (
        "Before choosing a compset, you have the option to apply filters to the list of "
        "compsets by indicating the models you are interested in. This is useful when you are "
        "only interested in compsets that include a specific model or set of models. If you "
        "are interested in all compsets, you can click *any* buttons for all component "
        "classes. "),
    "StandardCompset": (
        "Please select from the below list of compsets, where each compset is denoted by an "
        "alias followed by the initialization time and brief descriptions of the models "
        "included. You can type keywords in the search box to narrow down the list. For exact "
        "matches, you can use double quotes. Otherwise, the search will display all compsets "
        "containing one or more of the words in the search box."),
    "TimePeriod": (
        "Select the initialization time for the experiment. This influences the initial "
        "conditions and forcings used in the simulation. 1850 corresponds to pre-industrial "
        "conditions and is appropriate for fixed-time-period runs, e.g., for spinning up the "
        "model. 2000 is similarly appropriate for fixed-time-period runs, but with present-day "
        "conditions. HIST is appropriate for transient runs, e.g., for simulations from 1850 "
        "through 2015."),
    "Components": (
        "To build a custom component set, select models from each component class. Models "
        "beginning with the letter d (e.g., datm) are data models. Models beginning with the "
        "letter s, (e.g., sice) are stub models (placeholders that have no impact). Others are "
        "fully active models."),
    "ComponentPhysics": (
        "For each component, select the physics configuration. The physics configuration "
        "determines the complexity of the model and the computational cost. Refer to "
        "individual model documentations for more information."),
    "ComponentOptions": (
        "Component options, which are also known as modifiers, allow users to apply further "
        "customizations to the model physics. Switch between the tabs to select options for "
        "each component. The question marks next to the tab titles indicate the components for "
        "which no options have been selected yet. You have the option to apply more than one "
        "modifier by switching to multi selection mode, but be aware that visualCaseGen does "
        "not check for compatibility between multiple modifiers."),
    "Grid": (
        "The second major step in the configuration process is to choose a resolution, i.e., a "
        "collection of grids for each active and data model in the compset. You may choose to "
        "use a standard, out-of-the-box resolution or create a custom one by mixing and "
        "matching readily available model grids. In custom mode, you may also create new CLM "
        "and/or MOM6 grids using the auxiliary tools that come with visualCaseGen."),
    "StandardGrid": (
        "Please select from the below list of resolutions (collection of model grids). This "
        "list omits the resolutions that are known to be incompatible with the compset you have "
        "chosen in the first step. You may use the search box to further narrow down the list. "
        "For exact matches, you can use double quotes. Otherwise, the search will display all "
        "grids containing one or more of the words in the search box."),
    "CustomGridPath": (
        "Create a new, custom grid by mixing and matching standard model grids or by creating "
        "new MOM6 and/or CLM grids using the auxiliary tools that come with visualCaseGen. "
        "Before creating the new grid, specify a path where the new grid files will be stored. "
        "Also, specify the grid (resolution) name that will be used to refer to the new grid in "
        "the rest of the configuration process and afterwards."),
    "AtmosphereGrid": (
        "From the below list of standard atmosphere grids, select one to be used as the "
        "atmosphere grid within the new, custom CESM grid."),
    "OceanGridMode": (
        "You have the option to either use a standard ocean grid or, if you picked MOM6 as the "
        "ocean model, create a new ocean grid. If you choose to create a new ocean grid, you "
        "will be prompted to specify the grid extent, resolution, and other parameters. You "
        "will then be directed to a new notebook to create the new grid using the mom6_forge "
        "tool."),
    "OceanGrid": (
        "From the below list of standard ocean grids, select one to be used as the ocean grid "
        "within the new, custom CESM grid."),
    "NewOceanGrid": (
        "Specify the grid extent, resolution, and other parameters for the new ocean grid. Once "
        "all the parameters are specified, the Launch mom6_forge button will be enabled. "
        "Clicking the button will launch a new notebook. Execute all the cells in the notebook "
        "to create the new grid. Once all the cells are executed, return to this tab and click "
        "the Confirm Completion button to proceed to the next stage."),
    "OceanInitialConditions": (
        "Select the mode for specifying the initial conditions for the new ocean grid. You may "
        "either use the simple initial conditions or specify the initial temperature and "
        "salinity from a file. In the case of the simple initial conditions, the surface "
        "temperature is set to a constant reference value and salinity is fit accordingly. This "
        "is rather a simple configuration and users are encouraged to further customize the "
        "initial conditions in the user_nl_mom6 file once the case is created."),
    "SimpleIC": (
        "Set a uniform reference temperature for the new ocean grid. Salinity will be fit "
        "accordingly."),
    "FileIC": (
        "Specify the path to the initial temperature and salinity file for the new ocean "
        "grid."),
    "LandGridMode": (
        "Determine whether to use a standard land grid or modify an existing land grid."),
    "LandGrid": (
        "Select a standard land grid to be used as the land grid within the new, custom CESM "
        "grid."),
    "MeshMaskModifier": (
        "No active ocean component is selected, so the mesh mask modifier tool must be utilized "
        "to determine the land mask. Configure the mesh mask modifier tool as follows. Firstly, "
        "a land mesh file containing the coordinates of the land domain must be provided. If "
        "found, this will be auto-filled to a default mesh path. The second field is another "
        "land mask file that contains the final land mask. This file must be created by the "
        "user beforehand. You may then specify the variable and dimension names of latitude and "
        "longitude in the mask file. Finally, specify the output file name to be generated by "
        "the mesh_mask_modifier tool."),
    "Fsurdat": (
        "At this stage, you will be prompted to configure are run the fsurdat modifier tool to "
        "modify the surface data of the selected CLM grid. The properties to configure and "
        "modify include soil properties, vegetation properties, urban areas, etc. See CLM "
        "documentation for more information."),
    "RunoffGrid": (
        "From the below list of standard runoff grids, select one to be used as the runoff "
        "grid within the new, custom CESM grid."),
    "RunoffToOceanMapping": (
        "If the ocean model is MOM6, and unless there exists a standard mapping between the "
        "selected runoff grid and the custom ocean grid, a new mapping must be created using "
        "the mom6_forge mapping module."),
    "GlacierGrid": (
        "Select the glacier grid, i.e., the grid of the ice sheet model, to be used within the "
        "new, custom CESM grid. If the ice sheets of the compset allow only one glacier grid, "
        "this stage is skipped."),
    "WaveGridMode": (
        "Choose the wave grid for the new, custom CESM grid. If you created a custom ocean grid "
        "and waves are active (WW3), you may reuse that ocean grid as the wave grid; otherwise, "
        "select an existing (standard) wave grid."),
    "WaveGrid": (
        "Select an existing (standard) wave grid to use within the new, custom CESM grid."),
    "WaveInputFiles": (
        "Reusing the custom ocean grid as the wave grid requires generating the WW3 "
        "grid-preprocessor input files from the ocean grid. Click the button below to generate "
        "them, then click Confirm to proceed."),
    "Launch": (
        "Create and set up the case by specifying an existing path for its creation and a "
        "unique case name. Additionally, you'll need to choose the machine where the case will "
        "run. If CESM has been ported to the machine, the selection should be automatic. "
        "Otherwise, ensure that CESM is properly ported and the machine selection is accurate. "
        "If the machine requires a PROJECT id, you'll be prompted to provide it. When "
        "everything is set, click either the *Create Case* button or *Show Commands* to view "
        "the corresponding terminal commands."),
})

#: The heading of each branch of a Choice, by the branch's first stage. The frontends show the
#: stages of a branch as a group under its heading.
HEADINGS = MappingProxyType({
    "SupportLevel": "Standard compset",
    "TimePeriod": "Custom compset",
    "StandardGrid": "Standard grid",
    "CustomGridPath": "Custom grid",
    "OceanGrid": "Standard ocean grid",
    "NewOceanGrid": "New ocean grid",
    "SimpleIC": "Simple initial conditions",
    "FileIC": "Initial conditions from a file",
    "WaveGrid": "Standard wave grid",
    "WaveInputFiles": "Wave grid from the custom ocean grid",
})

#: The title and description of the land grid stage when the land grid is modified.
BASE_LAND_GRID = (
    "Base Land Grid",
    "Select a base CLM grid. In the following stages, you will be able modify its land mask "
    "and surface data using the auxiliary tools that come with CESM.")


def stage_text(session, stage):
    """Return the title and description of a stage, as the view of the stage shows them.

    The land grid stage is the base land grid when the land grid is modified, and the
    standard compset stage lists the supported compsets when only those are asked for.

    Parameters
    ----------
    session : Session
        A session of the CESM spec.
    stage : str
        The name of the stage.
    """
    configuration = session.configuration
    if stage == "LandGrid" and configuration.get("LND_GRID_MODE") == "Modified":
        return BASE_LAND_GRID
    if stage == "StandardCompset" and configuration.get("SUPPORT_LEVEL") == "Supported":
        return "Supported compsets", DESCRIPTIONS[stage]
    return TITLES[stage], DESCRIPTIONS[stage]
