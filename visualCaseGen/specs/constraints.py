"""The relational constraints of the CESM configuration, i.e., which combinations of models,
options, grids and parameters can run together.

Each constraint has an error message, which is also its name. The comments name the CESM
sources of the rules.


The rules on the runoff grid of a custom grid apply only with GRID_MODE = Custom. With a standard
resolution, CIME resolves the runoff grid.

The rules follow the CESM version of the catalog:
 - a set of values that its names identify, e.g., the JRA forcings of the data atmosphere or
   the spectral element grids, is computed from the catalog by a pattern on the names.
 - any other set is a fact about a few named values, listed here, e.g., the DATM forcings that
   CLM has a tuning mode for.
 - every value that a rule names is checked against the catalog. If the CESM version does not
   have it, the comparisons with it are decided (an equality is false), and a warning names it.
   A variable cannot take a value it does not have, so the rule says the same about the values
   the CESM version has.
"""

import logging
import re

import z3
from z3 import And, Implies, Not, Or

from ProConPy.kernel.spec import Constraint, Has, HasAny, HasAtMostOne, In, OneOfVar, SomeOfVar
from visualCaseGen.specs.variables import NEW, NONE

logger = logging.getLogger(__name__)

# Facts about named values. A value that the CESM version does not have is left out (see known).
#: The DATM modes that force a prognostic land model: those that CLM has a tuning mode for
#: (LND_TUNING_MODE, clm/cime_config/config_component.xml), except CPLHIST, which also forces
#: the other components.
DATM_LND_FORCINGS = ("QIA", "WISOQIA", "CRUJRA2024", "CRUJRA2024b", "CRUv7", "GSWP3v1",
                     "NLDAS2", "1PT")
#: The CAM7 model tops (-model_top in CAM_CONFIG_OPTS, cam/cime_config/config_component.xml).
CAM7_TOP = ("LT", "MT", "WA", "WX")
#: The CAM7 chemistry options that WACCM-X rejects: cam/bld/configure stops unless the -chem
#: package contains waccm_ma, which those of CT1MA (waccm_tsmlt_mam5) and CT4MA
#: (waccm_t4ma_mam5) do not.
WX_REJECTED_CHEM = ("CSO", "CT1S1", "CT1S2", "CT4S2", "CT1MA", "CT4MA")
#: The ocean grids that MOM6 has parameter templates for
#: (components/mom/param_templates/MOM_input.yaml).
MOM6_GRIDS = ("tx2_3v2", "tx2_3v3", "tx2_0v1", "tx0.25v1")


def options(catalog, model, keep):
    """Return the options of a model's physics that keep holds for, each once.

    Parameters
    ----------
    catalog : Catalog
        CIME's catalogs.
    model : str
        The model, e.g., datm.
    keep : callable
        A function of an option that returns True for the options to return.
    """
    result = []
    for physics in catalog.physics.get(model, []):
        for option in catalog.options[physics]:
            if keep(option) and option not in result:
                result.append(option)
    return tuple(result)


def grids(catalog, name, keep):
    """Return the component grids of one of CIME's grid names that keep holds for.

    Parameters
    ----------
    catalog : Catalog
        CIME's catalogs.
    name : str
        CIME's grid name, e.g., atm.
    keep : callable
        A function of a grid that returns True for the grids to return.
    """
    return tuple(grid for grid in catalog.domains.get(name, {}) if keep(grid))


def joined(variable):
    """Return the text of a multi-select variable, i.e., its options joined by its separator,
    e.g., "LT%CSO", as a z3 string. A comparison of the text with a literal holds when the
    options are exactly those of the literal, e.g., "(none)"; the spec turns it into tests on
    the set.

    Parameters
    ----------
    variable : SomeOfVar
        The variable, which has a separator.
    """
    if not (isinstance(variable, SomeOfVar) and variable.separator is not None):
        raise TypeError(f"{variable.name} has no text: it is not a SomeOfVar with a separator.")
    return z3.String(variable.name)


def has_an_option(variable):
    """Return the formula that holds when the options of a multi-select variable are not just
    "(none)", e.g., has_an_option(COMP_OCN_OPTION) holds for DOM.

    The formula compares the text of the options with "(none)" (see joined). Since "(none)"
    comes with no other option, it holds when the variable takes an option.

    Parameters
    ----------
    variable : SomeOfVar
        The variable, which has a separator.
    """
    return joined(variable) != NONE


def known(formula, variables, dropped):
    """Return a formula in which each comparison of a variable with a value that the variable
    does not have is replaced by its truth value: false for an equality or a Has, true for a
    disequality. The comparisons replaced are added to dropped.

    A text of a multi-select variable has a value when each of its options is one.

    Parameters
    ----------
    formula : z3 Boolean expression
        The formula.
    variables : dict of str to Var
        The variables, by name.
    dropped : set of str
        The comparisons replaced so far, as text.
    """
    replacements, seen = [], set()

    def has(variable, value):
        if isinstance(variable, SomeOfVar) and isinstance(value, str):
            return all(part in variable.values for part in value.split(variable.separator))
        return value in variable.values

    def visit(term):
        if term.get_id() in seen:
            return
        seen.add(term.get_id())
        if z3.is_select(term) and term.num_args() == 2 and z3.is_const(term.arg(0)) \
                and z3.is_string_value(term.arg(1)):
            # Has(variable, value)
            variable = variables.get(term.arg(0).decl().name())
            value = term.arg(1).as_string()
            if isinstance(variable, SomeOfVar) and value not in variable.values:
                replacements.append((term, z3.BoolVal(False)))
                dropped.add(f"{variable.name} has {value!r}")
            return
        is_equality = z3.is_eq(term)
        if is_equality or (z3.is_distinct(term) and term.num_args() == 2):
            for constant, literal in ((term.arg(0), term.arg(1)), (term.arg(1), term.arg(0))):
                if not (z3.is_const(constant) and z3.is_string_value(literal)):
                    continue
                variable = variables.get(constant.decl().name())
                if isinstance(variable, (OneOfVar, SomeOfVar)):
                    value = literal.as_string()
                    if not has(variable, value):
                        replacements.append((term, z3.BoolVal(not is_equality)))
                        dropped.add(f"{variable.name} = {value!r}")
                break
        for child in term.children():
            visit(child)

    visit(formula)
    return z3.substitute(formula, *replacements) if replacements else formula


def constraints(variables, catalog):
    """Return the relational constraints.

    The sets of values that their names identify, e.g., the JRA forcings of the data
    atmosphere, are computed from the catalog, so that they follow the CESM version. A value
    that a rule names and the CESM version does not have makes its comparisons false (an
    equality) or true (a disequality), and is logged as a warning.

    Parameters
    ----------
    variables : dict of str to Var
        The variables, by name.
    catalog : Catalog
        CIME's catalogs.
    """
    # The sets of values, from the catalog. z3's string functions (Contains, PrefixOf) would
    # make the solver very slow, so the rules use In() and HasAny() over these sets.
    aqp_modes = options(catalog, "docn", lambda o: re.search("AQ(UA)?P", o))
    jra_modes = options(catalog, "datm", lambda o: o.startswith("JRA"))
    drof_jra_modes = options(catalog, "drof", lambda o: o.startswith("JRA"))
    drof_iaf_modes = options(catalog, "drof", lambda o: o.startswith("IAF"))
    scam_modes = options(catalog, "cam", lambda o: o.startswith("SCAM"))
    simple_cam = tuple(catalog.options.get("Specialized", []))
    crop_modes = options(catalog, "clm", lambda o: "CROP" in o)
    ais_modes = options(catalog, "cism", lambda o: o.startswith("AIS-"))
    gris_modes = options(catalog, "cism", lambda o: o.startswith("GRIS-"))
    se_grids = grids(catalog, "atm", lambda g: g.startswith("ne"))
    mpas_grids = grids(catalog, "atm", lambda g: g.startswith("mpasa"))
    gaussian_grids = grids(catalog, "atm", lambda g: re.fullmatch(r"TL?\d+", g))
    mz_rof_grids = grids(catalog, "rof", lambda g: "mz" in g)
    # The CISM options that name no ice sheet (EVOLVE, NOEVOLVE), which stand for Greenland
    generic_cism = options(catalog, "cism",
                           lambda o: not (o.startswith("AIS-") or o.startswith("GRIS-")))
    greenland_modes = gris_modes + generic_cism
    greenland_grids = grids(catalog, "glc", lambda g: g.startswith("gris"))
    fates_modes = options(catalog, "clm", lambda o: o.startswith("FATES"))
    noanthro_modes = options(catalog, "clm", lambda o: "NOANTHRO" in o)

    # --- References to the variables by name, for convenience ---
    v = variables
    atm, lnd, ice, ocn = v["COMP_ATM"], v["COMP_LND"], v["COMP_ICE"], v["COMP_OCN"]
    rof, glc, wav = v["COMP_ROF"], v["COMP_GLC"], v["COMP_WAV"]
    atm_options, lnd_options = v["COMP_ATM_OPTION"], v["COMP_LND_OPTION"]
    ice_options, ocn_options = v["COMP_ICE_OPTION"], v["COMP_OCN_OPTION"]
    rof_options, glc_options = v["COMP_ROF_OPTION"], v["COMP_GLC_OPTION"]
    wav_options = v["COMP_WAV_OPTION"]
    atm_phys, lnd_phys = v["COMP_ATM_PHYS"], v["COMP_LND_PHYS"]
    inittime, grid_mode = v["INITTIME"], v["GRID_MODE"]
    atm_grid, ocn_grid, ice_grid = v["ATM_GRID"], v["OCN_GRID"], v["ICE_GRID"]
    rof_grid, glc_grid = v["ROF_GRID"], v["GLC_GRID"]
    ocn_grid_mode, ocn_grid_extent = v["OCN_GRID_MODE"], v["OCN_GRID_EXTENT"]
    ocn_cyclic_x, ocn_nx, ocn_ny = v["OCN_CYCLIC_X"], v["OCN_NX"], v["OCN_NY"]
    ocn_lenx, ocn_leny = v["OCN_LENX"], v["OCN_LENY"]
    ocn_ic_mode, t_ref, lnd_grid_mode = v["OCN_IC_MODE"], v["T_REF"], v["LND_GRID_MODE"]
    lnd_soil_color, lnd_dom_pft = v["LND_SOIL_COLOR"], v["LND_DOM_PFT"]
    lnd_max_sat_area, lnd_std_elev = v["LND_MAX_SAT_AREA"], v["LND_STD_ELEV"]
    rmax, fold = v["ROF_OCN_MAPPING_RMAX"], v["ROF_OCN_MAPPING_FOLD"]
    custom_grid = grid_mode == "Custom"
    all_stub_but_atm = And(lnd == "slnd", ice == "sice", ocn == "socn", rof == "srof",
                           glc == "sglc", wav == "swav")
    has_ais = HasAny(glc_options, ais_modes)
    has_greenland = HasAny(glc_options, greenland_modes)

    # --- Constraints ---
    rules = [
        (Not(And(atm == "satm", lnd == "slnd", ice == "sice", ocn == "socn", rof == "srof",
                 glc == "sglc", wav == "swav")),
         "At least one component must be an active or a data model"),

        # TODO: make this a soft constraint. No code was found that stops MOM6 with DWAV:
        # MOM6_WW3_CPL_METHOD becomes "none" for _DWAV (mom/cime_config/config_component.xml),
        # and no compset pairs them, so a test case would tell whether it runs.
        (Implies(ocn == "mom", wav != "dwav"),
         "MOM6 cannot be coupled with data wave component."),

        (Implies(atm == "cam", ice != "dice"),
         "CAM cannot be coupled with Data ICE."),

        (Implies(Or(rof == "rtm", rof == "mosart", rof == "mizuroute"), lnd == "clm"),
         "Active runoff models can only be selected if CLM is the land component."),

        (Implies(And(ocn == "mom", atm == "datm"), lnd == "slnd"),
         "When MOM is coupled with data atmosphere (datm), LND component must be stub (slnd)."),

        (Implies(And(atm == "datm", lnd == "clm"), And(ice == "sice", ocn == "socn")),
         "If CLM is coupled with DATM, then both ICE and OCN must be stub."),

        (Implies(atm == "satm", And(ice == "sice", rof == "srof", ocn == "socn")),
         "An active/data atmosphere is needed to force ocean, ice, and/or runoff models."),

        (Implies(lnd == "slnd", Or(ocn == "mom", glc == "sglc")),
         "GLC cannot be coupled with a stub land model, unless it is coupled with MOM6."),

        (Implies(ocn == "socn", ice == "sice"),
         "When ocean is made stub, ice must also be stub."),

        (Implies(lnd == "clm", rof != "drof"),
         "CLM cannot be coupled with a data runoff model."),

        (Implies(lnd == "dlnd", atm != "cam"),
         "CAM-DLND coupling is not supported."),

        (Implies(ocn == "docn", has_an_option(ocn_options)),
         "Must pick a valid DOCN option."),

        (Implies(ice == "dice", has_an_option(ice_options)),
         "Must pick a valid DICE option."),

        (Implies(atm == "datm", has_an_option(atm_options)),
         "Must pick a valid DATM option."),

        (Implies(rof == "drof", has_an_option(rof_options)),
         "Must pick a valid DROF option."),

        (Implies(wav == "dwav", has_an_option(wav_options)),
         "Must pick a valid DWAV option."),

        (Implies(In(lnd, ["clm", "dlnd"]), has_an_option(lnd_options)),
         "Must pick a valid LND option."),

        (Implies(glc == "cism", has_an_option(glc_options)),
         "Must pick a valid GLC option."),

        (Implies(Not(all_stub_but_atm),
                 Not(HasAny(atm_options, simple_cam))),
         "Simple CAM physics options can only be picked if all other components are stub."),

        # MOM6 only has MOM_input parameter templates for these grids
        # (components/mom/param_templates/MOM_input.yaml); a new grid is made for MOM6.
        (Implies(ocn == "mom", In(ocn_grid, MOM6_GRIDS + (NEW,))),
         "Not a valid MOM6 grid."),

        (Implies(HasAny(ocn_options, aqp_modes),
                 In(ocn_grid, ["0.9x1.25", "1.9x2.5", "4x5"])),
         "When in aquaplanet mode, the ocean grid must be set to f09, f19, or f45"),

        # CAM in CESM3 ships only FV, SE and MPAS horizontal grids
        # (cam/bld/config_files/horiz_grid.xml).
        (Implies(atm == "cam",
                 Not(In(atm_grid, gaussian_grids))),
         "Gaussian (spectral) grids such as T42, T62, and TL319 are for data atmosphere only; "
         "CAM has no such dycore grid."),

        # cam/bld/configure: "SCAM mode only works with SE dycore."
        (Implies(HasAny(atm_options, scam_modes), In(atm_grid, se_grids)),
         "SCAM (single-column CAM) only works with the spectral element dycore, i.e., an ne* "
         "grid."),

        (Implies(HasAny(atm_options, jra_modes), atm_grid == "TL319"),
         "JRA forcing can only be used with TL319 ATM grid."),

        (Implies(HasAny(atm_options, ["IAF", "NYF"]), atm_grid == "T62"),
         "Core2 forcing can only be used with T62 grid."),

        # cam/cime_config/config_component.xml has no bare "CAM" physics.
        (Implies(atm_phys == "Specialized", has_an_option(atm_options)),
         "A specialized CAM physics package must be selected."),

        (Implies(atm_phys == "Specialized", all_stub_but_atm),
         "Specialized (simple) CAM physics can only be picked if all other components are "
         "stub."),

        # %PORT builds the offline radiation driver (-offline_drv rad).
        (Implies(Has(atm_options, "PORT"), all_stub_but_atm),
         "PORT (offline radiation driver) can only be run with all other components stub."),

        # cam/bld/namelist_files/namelist_defaults_cam.xml has initial conditions for the CAM7
        # model tops on SE and MPAS grids only.
        (Implies(And(atm_phys == "CAM70", HasAny(atm_options, CAM7_TOP)),
                 In(atm_grid, se_grids + mpas_grids)),
         "CAM7 LT/MT/WA/WX physics only have initial conditions for spectral element (ne*) "
         "and MPAS grids."),

        # cam/bld/configure: "-chem must be set 'waccm_ma*' with the waccmx option."
        (Implies(atm_phys == "CAM70",
                 Not(And(Has(atm_options, "WX"), HasAny(atm_options, WX_REJECTED_CHEM)))),
         "WACCM-X (WX) requires a waccm_ma chemistry package (e.g., CT0MA); CAM's configure "
         "rejects the other chemistry options."),

        # MERRA2 meteorology covers 1975-2017 (cam/cime_config/config_component.xml,
        # use_cases/sd_cam6.xml).
        (Implies(HasAny(atm_options, ["SDYN", "NUDG"]), inittime == "HIST"),
         "Specified dynamics (SDYN) and nudged (NUDG) CAM configurations require the HIST "
         "initialization period."),

        # TODO: add a soft constraint that CAM60's 1PCT and 4xCO2 start in 1850. Their
        # descriptions keep "other forcings at 1850 piControl levels", and 4xCO2 only sets
        # co2vmr, which build-namelist removes when the use case sets flbc_file, as the 2000,
        # 2010 and HIST cam6 use cases do.

        # cam/cime_config/config_compsets.xml: all SCAM compsets are
        # CLM%SP + CICE%PRES + DOCN%DOM + SROF_SGLC_SWAV.
        (Implies(HasAny(atm_options, scam_modes),
                 And(rof == "srof", glc == "sglc", wav == "swav")),
         "SCAM runs a single column: runoff, land ice, and wave components must be stub."),

        # cam/cime_config/config_component.xml, "-aquaplanet".
        (Implies(HasAny(ocn_options, aqp_modes),
                 And(lnd == "slnd", ice == "sice", rof == "srof")),
         "Aquaplanet data ocean modes require stub land, sea ice, and runoff components."),

        # cice/cime_config/buildnml, cdeps/docn/cime_config/config_component.xml.
        (Implies(Has(ice_options, "PRES"), ocn == "docn"),
         "Prescribed CICE (%PRES) reads the SST/ice-fraction dataset provided by the data ocean "
         "(DOCN) and cannot be used with other ocean components."),

        # TODO: make this a soft constraint, and widen it: with DOCN, CICE uses PRES unless
        # DOCN is SOM, whatever the atmosphere. Only DOCN's SOM mode sends the freeze/melt
        # potential Fioo_q (cdeps/docn/docn_datamode_som_mod.F90, versus
        # docn_datamode_sstdata_mod.F90), and CICE skips a missing field without an error, so
        # a prognostic CICE over DOM never forms ice by freezing. No code stops the pair.
        (Implies(And(atm == "cam", Has(ocn_options, "DOM"), ice == "cice"),
                 Has(ice_options, "PRES")),
         "With CAM and a prescribed-SST data ocean (DOCN%DOM), CICE must run in prescribed mode "
         "(%PRES)."),

        # cdeps/docn/docn_datamode_som_mod.F90.
        # TODO: make the part about PRES a soft constraint. docn_datamode_som_mod.F90 has no
        # check for prescribed ice; the rule rests on what SOM is for, and on no compset using
        # the pair.
        (Implies(Has(ocn_options, "SOM"), And(ice != "sice", Not(Has(ice_options, "PRES")))),
         "The slab ocean model (DOCN%SOM) requires a prognostic (or data) sea ice model; "
         "prescribed ice is not supported."),

        # cdeps docn ocn_comp_nuopc.F90 aborts on the "interannual" datamode.
        (Not(Has(ocn_options, "IAF")),
         "DOCN%IAF (interannual) is not implemented in CDEPS docn."),

        # cdeps/datm/cime_config/config_component.xml has no DATM_MODE for it.
        (Not(Has(atm_options, "MOSARTTEST")),
         "DATM%MOSARTTEST is a test-only forcing with no DATM_MODE mapping."),

        # clm/cime_config/config_component.xml: LND_TUNING_MODE from the DATM forcing.
        (Implies(And(atm == "datm", lnd == "clm"),
                 HasAny(atm_options, DATM_LND_FORCINGS + ("CPLHIST",))),
         "CLM can only be forced by a land-forcing DATM mode (QIA, CRUJRA2024(b), CRUv7, "
         "GSWP3v1, NLDAS2, 1PT, CPLHIST)."),

        # LND_TUNING_MODE has no clm4_5_CRUJRA2024 (clm/cime_config/config_component.xml).
        (Implies(And(lnd_phys == "CLM45", atm == "datm"),
                 Not(HasAny(atm_options, ["CRUJRA2024", "CRUJRA2024b"]))),
         "CLM4.5 has no tuning mode for CRUJRA2024 forcing; use GSWP3v1 or CRUv7."),

        (Implies(HasAny(atm_options, DATM_LND_FORCINGS), ocn == "socn"),
         "Land-only DATM forcings (QIA, CRUJRA, CRUv7, GSWP3v1, NLDAS2, 1PT) cannot drive an "
         "ocean or sea ice model."),

        # OMIP protocols (CORE-II, JRA55-do) and all CESM C/G compsets.
        # TODO: make this a soft constraint. No code stops a DATM forcing with a DROF forcing
        # of another family, e.g., DATM%JRA with DROF%IAF, and a user may want that.
        # TODO: add a soft constraint that the DATM and DROF JRA options name the same
        # version: JRA with JRA, JRA-1p4-2018 with it or its AIS0 variants, JRA-1p5-2023 with
        # JRA-1p5-2023, and each JRA-RYF year with the same year. Each DROF JRA option reads
        # its own dataset and years (cdeps/drof/cime_config/stream_definition_drof.xml), and
        # every compset pairs identical names.
        # TODO: add a soft constraint that DICE%IAF goes with DATM%IAF: both read the CORE-II
        # interannual data of 1948-2009 (stream_definition_dice.xml, stream_definition_datm.xml).
        (Implies(And(atm == "datm", rof == "drof",
                     Not(HasAny(rof_options, ["NULL", "GLOFAS", "CPLHIST"]))),
                 And(Implies(Has(atm_options, "NYF"), Has(rof_options, "NYF")),
                     Implies(Has(atm_options, "IAF"), HasAny(rof_options, drof_iaf_modes)),
                     Implies(HasAny(atm_options, jra_modes),
                             HasAny(rof_options, drof_jra_modes)))),
         "Data atmosphere and data runoff forcings must come from the same dataset family (NYF, "
         "IAF, or JRA)."),

        # cmeps/cime_config/buildnml: runseq_D.
        (Implies(And(atm == "datm", ice == "cice", ocn == "docn"),
                 And(lnd == "slnd", wav == "swav")),
         "The DATM+CICE+DOCN run sequence never advances land or wave components; they must be "
         "stub."),

        # cmeps/cime_config/buildnml: runseq_TG.
        (Implies(And(lnd == "dlnd", glc == "cism"),
                 And(atm == "satm", ocn == "socn", ice == "sice", rof == "srof",
                     wav == "swav")),
         "The DLND+CISM (TG) run sequence only advances land and land ice; all other components "
         "must be stub."),

        # cdeps/dlnd: SCPL and GCPL export land-ice forcing.
        (Implies(And(lnd == "dlnd", In(glc, ["cism", "dglc"])),
                 HasAny(lnd_options, ["SCPL", "GCPL"])),
         "A data land model can only drive a land ice model in snow-coupling mode (SCPL or "
         "GCPL)."),

        # cmeps config_component_cesm.xml: GLC_TWO_WAY_COUPLING is keyed on "DGLC%".
        (Implies(glc == "dglc", has_an_option(glc_options)),
         "Must pick a valid DGLC option."),

        # Each ice sheet is named at most once. A rule of one GLC option would refuse what the
        # catalog has: the compset T1850Gag (CISM2%AIS-EVOLVE%GRIS-EVOLVE) and the model grids
        # of the two-sheet GLC grid ais8:gris4, e.g., f09_t232_ais8gris4. EVOLVE and NOEVOLVE,
        # which stand for Greenland, take no other option, as CISM's config_component.xml
        # matches them only alone (_CISM2%EVOLVE_); no compset of the catalog uses them.
        (Implies(glc == "cism",
                 And(HasAtMostOne(glc_options, ais_modes),
                     HasAtMostOne(glc_options, greenland_modes),
                     Not(And(has_ais, HasAny(glc_options, generic_cism))))),
         "CISM names each ice sheet once, as AIS-EVOLVE or AIS-NOEVOLVE, and GRIS-EVOLVE or "
         "GRIS-NOEVOLVE; EVOLVE and NOEVOLVE stand for Greenland alone and take no other "
         "option."),

        # cism/cime_config/buildnml: one GLC_GRID entry per ice sheet of the compset.
        (Implies(And(glc == "cism", has_ais, Not(has_greenland)), glc_grid == "ais8"),
         "An Antarctic-only (AIS) CISM configuration requires the ais8 GLC grid."),

        (Implies(And(glc == "cism", has_greenland, Not(has_ais)), In(glc_grid, greenland_grids)),
         "A Greenland-only (GRIS, or EVOLVE/NOEVOLVE) CISM configuration requires a gris4 or "
         "gris20 GLC grid."),

        (Implies(And(glc == "cism", has_ais, has_greenland), glc_grid == "ais8:gris4"),
         "Running both ice sheets (AIS and GRIS) requires the two-sheet ais8:gris4 GLC grid."),

        # CTSM: FATES does not support transient land use in CLM4.5 and CLM5.
        # TODO: make this a soft constraint. CLM's build-namelist accepts FATES with
        # 20thC_transient for clm4_5 and clm5_0; FATES only turns transient PFTs off, in every
        # version (CLMBuildNamelist.pm), and CLM60 has a FATES compset at HIST.
        (Implies(And(In(lnd_phys, ["CLM45", "CLM50"]), HasAny(lnd_options, fates_modes)),
                 inittime != "HIST"),
         "FATES with CLM4.5/CLM5 does not support transient (HIST) land use."),

        # clm/cime_config/config_component.xml: CLM_NML_USE_CASE for NOANTHRO.
        (Implies(HasAny(lnd_options, noanthro_modes), inittime == "1850"),
         "NOANTHRO (no anthropogenic forcing) CLM configurations are only defined for the 1850 "
         "period."),

        # cice/cime_config/namelist_definition_cice.xml has no grid file for tx0.25v1.
        (Implies(ice == "cice", ice_grid != "tx0.25v1"),
         "CICE has no grid file for the tx0.25v1 ocean/ice grid."),

        # cdeps/datm/cime_config/config_component.xml.
        (Implies(Has(atm_options, "NLDAS2"),
                 And(inittime == "2000", In(atm_grid, ["0.125nldas2", "CLM_USRDAT"]))),
         "NLDAS2 forcing is a regional CONUS dataset: it requires the 0.125nldas2 (or "
         "CLM_USRDAT) grid and the 2000 period."),

        (Implies(Has(atm_options, "1PT"),
                 In(atm_grid, ["1x1_mexicocityMEX", "1x1_vancouverCAN", "1x1_urbanc_alpha",
                               "CLM_USRDAT"])),
         "1PT tower forcing is only available for 1x1_mexicocityMEX, 1x1_vancouverCAN, "
         "1x1_urbanc_alpha, and CLM_USRDAT grids."),

        # CLMBuildNamelist.pm: these grids "must use a compset with CN and CROP turned on".
        (Implies(In(atm_grid, ["1x1_smallvilleIA", "1x1_cidadinhoBR", "1x1_numaIA"]),
                 HasAny(lnd_options, crop_modes)),
         "The 1x1_smallvilleIA, 1x1_cidadinhoBR, and 1x1_numaIA grids require a BGC-CROP land "
         "configuration."),

        # The direction files of mosart, rtm and mizuRoute; a "null" runoff grid is NULL mode.
        (Implies(rof == "mosart", In(rof_grid, ["r05", "0.125nldas2", "null"])),
         "MOSART only has routing input for the r05 and 0.125nldas2 runoff grids."),

        (Implies(rof == "rtm", In(rof_grid, ["r05", "r01", "null"])),
         "RTM only has routing input for the r05 and r01 runoff grids."),

        (Implies(rof == "mizuroute", In(rof_grid, mz_rof_grids + ("null",))),
         "mizuRoute requires one of the mizuRoute (*mz) runoff grids."),

        (Implies(In(rof_grid, ["rx1", "JRA025", "JRA025v2", "GLOFAS"]),
                 In(rof, ["drof", "srof"])),
         "The rx1, JRA025, and GLOFAS runoff grids are data runoff (DROF) grids and cannot be "
         "used with an active runoff model."),

        # The tools that make new grids
        (Implies(And(ocn == "mom", lnd == "slnd", ice == "sice"), ocn_leny < 180.0),
         "If LND and ICE are stub, custom MOM6 grid must exclude poles (singularity)."),

        (Implies(And(ocn != "mom", lnd != "clm"), grid_mode == "Standard"),
         "Custom grids can only be generated when MOM6 and/or CLM are selected."),

        (Implies(ocn != "mom", ocn_grid_mode == "Standard"),
         "Custom OCN grids can only be generated for MOM6."),

        (And(ocn_nx >= 2, ocn_ny >= 2, (ocn_nx * ocn_ny) >= 16),
         "MOM6 grid dimensions too small."),

        (And(ocn_nx < 10000, ocn_ny < 10000),
         "MOM6 grid dimensions too big."),

        (Implies(ocn_grid_extent == "Regional", Not(ocn_cyclic_x)),
         "Regional ocean domain cannot be reentrant (due to an ESMF limitation.)"),

        (Implies(ocn_grid_extent == "Global", ocn_cyclic_x),
         "Global ocean domains must be reentrant in the x-direction."),

        (Implies(ocn_grid_extent == "Global", ocn_lenx == 360.0),
         "Global ocean model domains must have a length of 360 degrees in the x-direction."),

        (And(ocn_leny > 0.0, ocn_leny <= 180.0),
         "OCN grid length in Y direction must be <= 180.0."),

        (And(ocn_lenx > 0.0, ocn_lenx <= 360.0),
         "OCN grid length in X direction must be <= 360.0."),

        (Implies(ocn_ic_mode == "Simple", And(t_ref >= -2.0, t_ref <= 40.0)),
         "Reference temperature must be between -2 and 40 degrees Celsius."),

        (Implies(lnd != "clm", lnd_grid_mode == "Standard"),
         "Custom LND grids can only be generated for CLM."),

        (And(0 <= lnd_soil_color, lnd_soil_color <= 20),
         "Soil color must be set to an integer value between 0 and 20"),

        (lnd_dom_pft >= 0.0,
         "PFT/CFT must be set to a nonnegative number"),

        (lnd_dom_pft <= 78,
         "PFT/CFT index cannot exceed 78 (the last crop functional type)."),

        (And(0 <= lnd_max_sat_area, lnd_max_sat_area <= 1),
         "Max fraction of saturated area must be set to a value between 0 and 1."),

        (lnd_std_elev >= 0.0,
         "Standard deviation of elevation must be a nonnegative number."),

        # The runoff grid of a custom grid
        (Implies(custom_grid, Implies(In(rof_grid, ["JRA025", "rx1"]), rof == "drof")),
         "JRA025 and rx1 runoff grids can only be selected if DROF is the runoff component."),

        (Implies(custom_grid, Implies(rof_grid == "r05mz", rof == "mizuroute")),
         "r05mz runoff grid can only be selected if MIZUROUTE is the runoff component."),

        # TODO: include DROF's IAFAIS00, IAFAIS45 and IAFAIS55, whose streams use the rx1 mesh
        # (cdeps/drof/cime_config/stream_definition_drof.xml), i.e., ("NYF",) + drof_iaf_modes.
        # The legacy rule names NYF and IAF only, so the test that compares the rules needs a
        # way to record a deliberate correction first.
        (Implies(custom_grid, HasAny(rof_options, ["NYF", "IAF"]) == (rof_grid == "rx1")),
         "When Core2 forcing is selected for the ocean component, the runoff grid must be set "
         "to rx1."),

        (Implies(custom_grid, HasAny(rof_options, drof_jra_modes) == (rof_grid == "JRA025")),
         "When JRA forcing is selected for the ocean component, the runoff grid must be set to "
         "JRA025."),

        (Implies(custom_grid, Has(rof_options, "GLOFAS") == (rof_grid == "GLOFAS")),
         "When GLOFAS forcing is selected for the ocean component, the runoff grid must be set "
         "to GLOFAS."),

        # The runoff to ocean map
        (rmax > 0,
         "ROF_OCN_MAPPING_RMAX must be a positive number."),

        (fold > 0,
         "ROF_OCN_MAPPING_FOLD must be a positive number."),

        (rmax <= 4000,
         "ROF_OCN_MAPPING_RMAX must be less than or equal to 4000 km."),

        (fold <= 8000,
         "ROF_OCN_MAPPING_FOLD must be less than or equal to 8000 km."),
    ]
    dropped = set()
    result = [Constraint(message, known(formula, v, dropped), message)
              for formula, message in rules]
    if dropped:
        logger.warning("The relational constraints name values that this CESM version does not "
                       "have, so their comparisons are decided: %s.", ", ".join(sorted(dropped)))
    return result
