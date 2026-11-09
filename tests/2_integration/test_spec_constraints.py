"""Tests that the relational constraints are accepted as constraints of a kernel spec."""

import logging

import pytest
import z3
from z3.z3util import get_vars

from ProConPy.config_var import ConfigVar, cvars
from ProConPy.config_var_bool import ConfigVarBool
from ProConPy.config_var_int import ConfigVarInt
from ProConPy.config_var_real import ConfigVarReal
from ProConPy.config_var_str_ms import ConfigVarStrMS
from ProConPy.csp_solver import csp
from ProConPy.kernel.spec import (
    BoolVar, Constraint, NumericVar, OneOfVar, SomeOfVar, Spec, SpecError, Stage,
    formula_variables,
)
from ProConPy.stage import Stage as LegacyStage
from visualCaseGen.cime_interface import CIME_interface
from visualCaseGen.initialize_configvars import initialize_configvars
from visualCaseGen.initialize_stages import initialize_stages
from visualCaseGen.initialize_widgets import initialize_widgets
from visualCaseGen.specs.options import set_options
from visualCaseGen.specs.relational_constraints import get_relational_constraints

# do not show logger output
logger = logging.getLogger()
logger.setLevel(logging.CRITICAL)


@pytest.fixture(scope="module")
def relational_constraints():
    """Initialize the variables and return the relational constraints as Constraint objects."""
    ConfigVar.reboot()
    LegacyStage.reboot()
    cime = CIME_interface()
    initialize_configvars(cime)
    initialize_widgets(cime)
    initialize_stages(cime)
    set_options(cime)
    constraints = get_relational_constraints(cvars)
    csp.initialize(cvars, constraints, LegacyStage.first())
    return [
        Constraint(f"relational constraint {i}", formula, message)
        for i, (formula, message) in enumerate(constraints.items())
    ]


def compared_literals(constraints):
    """Return, for each variable name, the string literals the constraints compare it with."""
    literals, seen = {}, set()
    todo = [c.formula for c in constraints]
    while todo:
        expr = todo.pop()
        if expr.get_id() in seen:
            continue
        seen.add(expr.get_id())
        if z3.is_eq(expr) or z3.is_distinct(expr):
            for a, b in ((expr.arg(0), expr.arg(1)), (expr.arg(1), expr.arg(0))):
                if z3.is_const(a) and z3.is_string_value(b) and not z3.is_string_value(a):
                    literals.setdefault(str(a), set()).add(b.as_string())
        todo.extend(expr.children())
    return literals


def declarations(constraints):
    """Return a declaration for each variable that the constraints use.

    The domains of the string variables come from tables, which this test does not build, and
    many of their option lists are set only as stages progress. So the values of a string
    variable are its current options and the literals the constraints compare it with.
    """
    literals = compared_literals(constraints)
    names = sorted(set().union(*(formula_variables(c.formula) for c in constraints)))
    variables = []
    for name in names:
        var = cvars[name]
        if isinstance(var, ConfigVarInt):
            variables.append(NumericVar(name, "int"))
        elif isinstance(var, ConfigVarReal):
            variables.append(NumericVar(name, "real"))
        elif isinstance(var, ConfigVarBool):
            variables.append(BoolVar(name))
        else:
            values = set(var.options if var.has_options() else ()) | literals.get(name, set())
            if isinstance(var, ConfigVarStrMS):
                elements = {e for value in values for e in value.split("%") if e}
                variables.append(SomeOfVar(name, sorted(elements), separator="%"))
            else:
                variables.append(OneOfVar(name, sorted(values)))
    return variables


def test_relational_constraints_are_accepted(relational_constraints):
    variables = declarations(relational_constraints)
    spec = Spec(variables, relational_constraints, (),
                [Stage("All", [v.name for v in variables])])
    assert len(spec.constraints) == len(relational_constraints) > 0
    assert len(spec.assertions()) >= len(relational_constraints)


def test_joined_literals_become_set_equalities(relational_constraints):
    """After normalizing, no multi-select variable is compared as text."""
    variables = declarations(relational_constraints)
    spec = Spec(variables, relational_constraints, (),
                [Stage("All", [v.name for v in variables])])
    multi = {v.name for v in variables if isinstance(v, SomeOfVar)}
    compared = 0
    for constraint in relational_constraints:
        before = compared_literals([constraint])
        compared += sum(1 for name in before if name in multi)
        normalized = Constraint(constraint.name, spec.normalize(constraint.formula), "")
        assert not set(compared_literals([normalized])) & multi, constraint.message
    assert compared > 0


def test_constraint_variables_match_z3(relational_constraints):
    for constraint in relational_constraints:
        expected = {str(var) for var in get_vars(constraint.formula)}
        assert formula_variables(constraint.formula) == expected, constraint.message


def test_undeclared_variable_in_relational_constraint(relational_constraints):
    variables = [v for v in declarations(relational_constraints) if v.name != "COMP_WAV"]
    with pytest.raises(SpecError, match="uses variable 'COMP_WAV', which is not declared"):
        Spec(variables, relational_constraints, (), [Stage("All", [v.name for v in variables])])
