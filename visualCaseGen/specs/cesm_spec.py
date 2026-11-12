"""The kernel spec of the CESM configuration.

The spec consists of:
 - the variables that CIME's catalogs give (see variables), with the defaults of inputs.
 - the variables declared by hand (see inputs).
 - the tables T1-T5 and their constraints (see tables).
 - the relational constraints (see constraints).
 - the pipeline (see visualCaseGen.pipeline).
"""

from ProConPy.kernel.spec import Spec
from visualCaseGen.pipeline import pipeline
from visualCaseGen.specs.constraints import constraints
from visualCaseGen.specs.inputs import inputs, with_defaults
from visualCaseGen.specs.tables import tables
from visualCaseGen.specs.variables import variables


def cesm_spec(catalog):
    """Return the kernel spec of the CESM configuration.

    Parameters
    ----------
    catalog : Catalog
        CIME's catalogs.
    """
    declared, _ = variables(catalog)
    declared = with_defaults(declared)
    declared.update(inputs(catalog))
    table_list, table_constraints = tables(catalog, declared)
    return Spec(list(declared.values()), constraints(declared, catalog) + table_constraints,
                table_list, pipeline(declared))
