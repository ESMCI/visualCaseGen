"""The CESM tables, i.e., what CIME's catalogs allow, as kernel tables and constraints.

The tables consist of:
 - T1, the components: the physics of each model, the physics that allow each option, and
   the start times of a custom compset.
 - T2, the compset catalog: one row per compset alias.
 - T3, the compset filters: the supported compsets, the model filters and the supported grids.
 - T4, the resolutions: which compsets each resolution is compatible with, and the grids it
   gives, as CIME resolves them.
 - T5, the custom grids: the component grids a custom grid can use, and the grids that CIME
   then resolves.
Each table and constraint gives, in its provenance, the files its rows come from.

CIME resolves a resolution for a compset in three steps:
 - the default-grid rules are read in order, and for each grid the last rule whose regex
   matches the compset long name gives a value.
 - the resolution's explicit grids replace those values, except where a rule gave "null".
 - a grid with no value is "null", and the mask grid is the ocean grid unless the resolution
   gives one.
A custom grid is resolved the same way, as a resolution whose explicit grids are the ones the
user chose.
"""

import collections

import z3

from ProConPy.kernel.spec import Constraint, Has, HasAtMostOne, In, OneOfVar, Table
from visualCaseGen.specs.catalog import blank_wins, first_holding, resolved, search
from visualCaseGen.specs.cime_catalog import CLASSES, NULL, physics_text
from visualCaseGen.specs.variables import FILTER_ANY, FILTER_NONE, GRID_VARIABLES, NEW, NONE


def same_value(x, y):
    """Return the formula that two OneOfVars take the same value.

    It is the Or, over the values they share, of both taking that value, e.g., Or(And(x == "a",
    y == "a"), And(x == "b", y == "b")). It means x == y, written so that the encoding needs no
    case for each pair of values.
    """
    if not (isinstance(x, OneOfVar) and isinstance(y, OneOfVar)):
        raise TypeError(f"same_value needs two OneOfVars, not {x!r} and {y!r}.")
    shared = [v for v in x.values if v in set(y.values)]
    return z3.Or([z3.And(x == v, y == v) for v in shared]) if shared else z3.BoolVal(False)


def long_name_parts(variables):
    """Return the parts of a compset long name, for the catalog compiler.

    The long name is the start time, then for each class its physics and one part per option,
    in the order of the option variable's values. An option part writes "%" and the option
    when the option is chosen, and nothing otherwise. The option "(none)" writes nothing.
    """
    parts = [[(t, variables["INITTIME"] == t) for t in variables["INITTIME"].values]]
    for c in CLASSES:
        physics = variables[f"COMP_{c}_PHYS"]
        parts.append([("_" + physics_text(p), physics == p) for p in physics.values])
        option = variables[f"COMP_{c}_OPTION"]
        for o in option.values:
            if o != NONE:
                has = Has(option, o)
                parts.append([("", z3.Not(has)), ("%" + o, has)])
    return parts


class _Builder:
    """The formulas that the tables share: compiled regexes, default-grid rules, resolved grids
    and provenance strings, each built once."""

    def __init__(self, catalog, variables):
        self.catalog, self.v = catalog, variables
        self.parts = long_name_parts(variables)
        self._searches, self._provenances, self._rules, self._resolved = {}, {}, {}, {}

    def search(self, regex):
        """Return the formula that the compset long name matches a regex."""
        if regex not in self._searches:
            self._searches[regex] = search(regex, self.parts)
        return self._searches[regex]

    def rules(self, grid):
        """Return the default-grid rules of one of CIME's grid names, as (formula, value)."""
        if grid not in self._rules:
            self._rules[grid] = [(self.search(rx), value)
                                 for name, rx, value in self.catalog.defaults if name == grid]
        return self._rules[grid]

    def resolved(self, name, grid, explicit):
        """Return resolved(...) for a grid variable, the rules of one of CIME's grid names and
        an explicit grid or None."""
        key = (name, grid, explicit)
        if key not in self._resolved:
            self._resolved[key] = resolved(self.v[name], self.rules(grid), explicit, NULL)
        return self._resolved[key]

    def provenance(self, paths):
        """Return the provenance of rows read from files."""
        key = tuple(sorted(set(paths)))
        if key not in self._provenances:
            self._provenances[key] = self.catalog.provenance(key)
        return self._provenances[key]

    def component_files(self, c):
        """Return the config_component.xml files of the models of a class."""
        files = self.catalog.component_files
        return [files[m] for m in self.catalog.models[c] if m in files]

    def compset_files(self):
        """Return the config_compsets.xml files."""
        return [s.source for s in self.catalog.compsets]

    def compatible(self, entry):
        """Return the formula that a compset is compatible with a resolution entry."""
        conditions = []
        if entry.compset:
            conditions.append(self.search(entry.compset))
        if entry.not_compset:
            conditions.append(z3.Not(self.search(entry.not_compset)))
        if not conditions:
            return z3.BoolVal(True)
        return conditions[0] if len(conditions) == 1 else z3.And(conditions)

    def grids(self, explicit, mask):
        """Return, for each grid variable, the formula that it takes the grid that CIME
        resolves for explicit grids (by CIME's grid name) and a mask grid or None."""
        result = {}
        for grid, names in GRID_VARIABLES.items():
            for name in names:
                result[name] = self.resolved(name, grid, explicit.get(grid))
        if mask is not None:
            result["MASK_GRID"] = self.v["MASK_GRID"] == mask
        else:
            result["MASK_GRID"] = self.resolved("MASK_GRID", "ocnice", explicit.get("ocnice"))
        return result


def _t1(b):
    """Return the tables and constraints of the components (T1)."""
    catalog, v = b.catalog, b.v
    tables, constraints = [], []
    for c in CLASSES:
        model, physics, option = v[f"COMP_{c}"], v[f"COMP_{c}_PHYS"], v[f"COMP_{c}_OPTION"]
        source = b.provenance(b.component_files(c))
        tables.append(Table(f"{c} physics", (model.name, physics.name),
                            [(m, p) for m in model.values for p in catalog.physics.get(m, [])],
                            provenance=source))
        allowing = collections.defaultdict(list)
        for p in physics.values:
            for o in catalog.options[p]:
                allowing[o].append(p)
        # One table per option: the physics that allow it
        for o in option.values:
            if o != NONE:
                tables.append(Table(f"{c} option {o}", (physics.name,),
                                    [(p,) for p in allowing[o]], guard=Has(option, o),
                                    provenance=source))
        others = [z3.Not(Has(option, o)) for o in option.values if o != NONE]
        constraints.append(Constraint(
            f"{c} options or (none)",
            z3.And(z3.Or([Has(option, o) for o in option.values]),
                   z3.Implies(Has(option, NONE), z3.And(others))),
            f"Choose {NONE} or at least one {c} option, not both.", provenance=source))
        # How many options each model takes, which create_newcase checks
        for m in model.values:
            mine = [o for o in option.values
                    if any(o in catalog.options[p] for p in catalog.physics.get(m, []))]
            count = _option_count(option, mine, catalog.modifier_modes.get(m, "*"))
            if count is not None:
                formula, text = count
                constraints.append(Constraint(f"{c} {m} option count",
                                              z3.Implies(model == m, formula),
                                              f"{m.upper()} takes {text}.", provenance=source))
    # A custom compset can use the start times of the catalog compsets
    tables.append(Table("custom compset start times", ("INITTIME",),
                        [(t,) for t in catalog.inittimes], guard=v["COMPSET_MODE"] == "Custom",
                        provenance=b.provenance(b.compset_files())))
    return tables, constraints


def _option_count(option, options, mode):
    """Return the formula that a model's options hold to by its modifier_mode (see
    Catalog.modifier_modes), with its text, or None for "*", any number.

    Parameters
    ----------
    option : SomeOfVar
        The options of the model's class.
    options : sequence of str
        The options of the model.
    mode : str
        "1" exactly one option, "+" one or more, "?" at most one, or "*".
    """
    if mode == "1":
        return z3.And(z3.Not(Has(option, NONE)), HasAtMostOne(option, options)), \
            "exactly one option"
    if mode == "+":
        return z3.Not(Has(option, NONE)), "one or more options"
    if mode == "?":
        return HasAtMostOne(option, options), "at most one option"
    return None


def _option_cell(options):
    """Return the options of a compset component as a table cell."""
    return frozenset(options) if options else frozenset({NONE})


def _t2(b):
    """Return the compset catalog (T2)."""
    v = b.v
    columns = (["COMPSET_ALIAS", "INITTIME"]
               + [f"COMP_{c}{s}" for s in ("", "_PHYS", "_OPTION") for c in CLASSES])
    rows = []
    for s in b.catalog.compsets:
        rows.append([s.alias, s.inittime] + [s.components[c][0] for c in CLASSES]
                    + [s.components[c][1] for c in CLASSES]
                    + [_option_cell(s.components[c][2]) for c in CLASSES])
    return [Table("compset catalog", columns, rows, guard=v["COMPSET_MODE"] == "Standard",
                  provenance=b.provenance(b.compset_files()))]


def _t3(b):
    """Return the compset filters (T3)."""
    catalog, v = b.catalog, b.v
    source = b.provenance(b.compset_files())
    standard = v["COMPSET_MODE"] == "Standard"
    supported = v["SUPPORT_LEVEL"] == "Supported"
    tables = [Table("supported compsets", ("COMPSET_ALIAS",),
                    [(s.alias,) for s in catalog.compsets if catalog.supported_grids[s.alias]],
                    guard=z3.And(standard, supported), provenance=source)]
    for c in CLASSES:
        model_filter = v[f"COMP_{c}_FILTER"]
        rows = []
        for f in model_filter.values:
            for s in catalog.compsets:
                # "none" keeps the compsets with a stub or dead model of the class
                if f == FILTER_NONE:
                    keep = "S" + c in s.lname or "X" + c in s.lname
                else:
                    keep = f != FILTER_ANY and f.upper() in s.lname
                if keep:
                    rows.append((f, s.alias))
        tables.append(Table(f"{c} filter", (model_filter.name, "COMPSET_ALIAS"), rows,
                            guard=z3.And(standard, v["SUPPORT_LEVEL"] == "All",
                                         model_filter != FILTER_ANY), provenance=source))
    aliases = set(v["GRID"].values)
    rows = [(s.alias, g) for s in catalog.compsets for g in catalog.supported_grids[s.alias]
            if g in aliases]
    tables.append(Table("supported grids", ("COMPSET_ALIAS", "GRID"), rows,
                        guard=z3.And(standard, supported, v["GRID_MODE"] == "Standard"),
                        provenance=source))
    return tables


def _t4(b):
    """Return the resolutions (T4) as constraints: one for the compatible compsets and one per
    grid variable.

    For each resolution, the compsets it is compatible with and the grids it gives are written
    as formulas over the compset variables. An alias with several entries uses the first entry
    that is compatible with the compset, and none when that entry is a dropped one. The entries
    that an earlier entry hides are left out.
    """
    catalog, v = b.catalog, b.v
    source = b.provenance([catalog.resolutions_file])
    standard = v["GRID_MODE"] == "Standard"
    hidden = {id(e) for e in catalog.unreachable_entries()}
    by_alias = collections.defaultdict(list)
    for e, dropped in catalog.all_entries:
        if id(e) not in hidden:
            by_alias[e.alias].append((e, dropped))
    compatible, grids = [], collections.defaultdict(list)
    for alias, entries in by_alias.items():
        if all(dropped for _, dropped in entries):
            continue
        chosen = v["GRID"] == alias
        firsts = first_holding([b.compatible(e) for e, _ in entries])
        kept = [(first, e) for first, (e, dropped) in zip(firsts, entries) if not dropped]
        compatible.append(z3.Implies(z3.And(standard, chosen),
                                     z3.Or([f for f, _ in kept]) if len(kept) > 1 else kept[0][0]))
        for first, e in kept:
            used = z3.And(standard, chosen, first) if len(entries) > 1 \
                else z3.And(standard, chosen)
            for name, formula in b.grids(e.grids, e.mask).items():
                grids[name].append(z3.Implies(used, formula))
    constraints = [Constraint("resolutions: compatible compsets", z3.And(compatible),
                              "The resolution is not compatible with the compset.",
                              provenance=source)]
    for name, formulas in grids.items():
        constraints.append(Constraint(f"resolutions: {name}", z3.And(formulas),
                                      f"The resolution gives another {name}.",
                                      provenance=source))
    return constraints


def _t5(b):
    """Return the tables and constraints of the custom grids (T5).

    A custom grid is resolved as a resolution whose explicit grids are the atmosphere, land,
    ocean and runoff grids, the last "null" for a stub runoff, and the glacier and wave grids
    where there is a glacier or wave component. So a grid is "null" where a default-grid rule
    gives "null", e.g., the land grid with a stub land, and the ice and mask grids are the
    ocean grid. Where a grid is not "null", it is one of the component grids of its table,
    except in these cases:
     - a data ocean takes the atmosphere grid.
     - a land other than clm takes the atmosphere grid.
     - a wave grid that follows a custom ocean grid takes the ocean grid.
     - a new ocean grid, i.e., one made in the session, is "(new)". The ice and mask grids, and
       a wave grid that follows it, are then "(new)" too.
    The first two copy the atmosphere grid that CIME resolves, which is "null" with a stub
    atmosphere, where the case creator copies the grid the user chose. The constraint that
    allows custom grids only with MOM6 or CLM keeps a session from reaching these cases.

    This is the resolution that the case creator must write. The case creator writes no
    glacier grid yet, so CIME gives a case the glacier grid of the default-grid rules, gris4
    for a glacier model, whatever GLC_GRID is: a case with gris20, ais8 or ais8:gris4 needs a
    case creator that writes GLC_GRID.
    """
    catalog, v = b.catalog, b.v
    # The component grids, and the default-grid rules and resolutions that constrain them
    source = b.provenance([catalog.component_grids_file, catalog.resolutions_file])
    rules_source = b.provenance([catalog.resolutions_file])
    options = "visualCaseGen/specs/grid_options.py"
    creator = "visualCaseGen/custom_widget_types/case_creator.py"
    custom = v["GRID_MODE"] == "Custom"
    null = {grid: blank_wins(b.rules(grid), NULL) for grid in ("atm", "lnd", "ocnice", "rof",
                                                               "glc", "wav")}
    tables, constraints = [], []

    def add(name, grid, guard, label, joined=()):
        # The compsets that each grid is compatible with
        terms = {}
        for domain, d in catalog.domains[grid].items():
            terms[domain] = []
            if d.compset_constr:
                terms[domain].append(b.search(d.compset_constr))
            if d.not_compset_constr and not d.is_default:
                terms[domain].append(z3.Not(b.search(d.not_compset_constr)))
        # A name that joins grids with ":" is compatible where each of them is
        for grid_name in joined:
            terms[grid_name] = [t for part in grid_name.split(":") for t in terms[part]]
        rows = [(grid_name,) for grid_name in terms]
        conditions = [z3.Implies(v[name] == grid_name, z3.And(t))
                      for grid_name, t in terms.items() if t]
        guard = z3.And([custom, z3.Not(null[grid])] + ([guard] if guard is not None else []))
        tables.append(Table(f"custom {label} grids", (name,), rows, guard=guard,
                            provenance=source))
        if conditions:
            constraints.append(Constraint(
                f"custom {label} grids: compatible compsets",
                z3.Implies(guard, z3.And(conditions)),
                f"The custom {label} grid is not compatible with the compset.",
                provenance=source))

    ocean_standard = v["OCN_GRID_MODE"] == "Standard"
    data_ocean = v["COMP_OCN_PHYS"] == "DOCN"
    clm = v["COMP_LND"] == "clm"
    stub_runoff = v["COMP_ROF"] == "srof"
    wave_standard = v["WAV_GRID_MODE"] == "Standard"
    add("ATM_GRID", "atm", None, "atmosphere")
    add("OCN_GRID", "ocnice", z3.And(ocean_standard, z3.Not(data_ocean)), "ocean")
    add("LND_GRID", "lnd", clm, "land")
    add("ROF_GRID", "rof", z3.Not(stub_runoff), "runoff")
    # The glacier grids include the names that join them with ":", one per ice sheet, as the
    # resolutions write them, e.g., ais8:gris4
    glacier = catalog.domains["glc"]
    joined = sorted({e.grids["glc"] for e in catalog.entries
                     if ":" in e.grids.get("glc", "")
                     and all(part in glacier for part in e.grids["glc"].split(":"))})
    add("GLC_GRID", "glc", None, "glacier", joined)
    add("WAV_GRID", "wav", wave_standard, "wave")
    nulls = [z3.Implies(null[grid], z3.And([v[name] == NULL for name in GRID_VARIABLES[grid]]))
             for grid in null]
    rules = [
        ("custom grids: null", z3.And(nulls), "A default-grid rule gives this grid as null.",
         rules_source),
        ("custom grids: ice and mask", z3.And(same_value(v["ICE_GRID"], v["OCN_GRID"]),
                                             same_value(v["MASK_GRID"], v["OCN_GRID"])),
         "The ice and mask grids of a custom grid are the ocean grid.", rules_source),
        ("custom grids: data ocean",
         z3.Implies(z3.And(ocean_standard, data_ocean, z3.Not(null["ocnice"])),
                    same_value(v["OCN_GRID"], v["ATM_GRID"])),
         "A data ocean takes the atmosphere grid.", options),
        ("custom grids: land without clm",
         z3.Implies(z3.And(z3.Not(clm), z3.Not(null["lnd"])),
                    same_value(v["LND_GRID"], v["ATM_GRID"])),
         "A land other than clm takes the atmosphere grid.", options),
        ("custom grids: stub runoff", z3.Implies(stub_runoff, v["ROF_GRID"] == NULL),
         "A stub runoff has the runoff grid null.", options),
        ("custom grids: wave on the ocean grid",
         z3.Implies(z3.And(v["WAV_GRID_MODE"] == "Custom Ocean Grid", z3.Not(null["wav"])),
                    same_value(v["WAV_GRID"], v["OCN_GRID"])),
         "A wave grid that follows the custom ocean grid takes the ocean grid.", creator),
        ("custom grids: new ocean grid",
         (v["OCN_GRID_MODE"] == "Create New") == (v["OCN_GRID"] == NEW),
         "A new ocean grid is the ocean grid made in the session.", creator),
        ("custom grids: wave grid mode",
         z3.If(z3.And(v["COMP_WAV"] == "ww3", v["OCN_GRID_MODE"] == "Create New"),
               In(v["WAV_GRID_MODE"], ["Custom Ocean Grid", "Standard"]),
               wave_standard),
         "A wave grid can follow the ocean grid only for ww3 with a new ocean grid.",
         "visualCaseGen/specs/grid_options.py"),
    ]
    for name, formula, message, provenance in rules:
        constraints.append(Constraint(name, z3.Implies(custom, formula), message,
                                      provenance=provenance))
    return tables, constraints


def tables(catalog, variables):
    """Return the CESM tables T1-T5 and the constraints that go with them.

    Parameters
    ----------
    catalog : Catalog
        CIME's catalogs.
    variables : dict of str to Var
        The variables, as variables.variables returns them.

    Returns
    -------
    list of Table, and list of Constraint
    """
    b = _Builder(catalog, variables)
    t1, c1 = _t1(b)
    t5, c5 = _t5(b)
    return t1 + _t2(b) + _t3(b) + t5, c1 + _t4(b) + c5
