"""Tests that the kernel engine answers queries on the relational constraints."""

import time

from ProConPy.kernel.engine import Engine
from ProConPy.kernel.spec import NumericVar, Spec, Stage
from test_spec_constraints import declarations, relational_constraints  # noqa: F401


def test_engine_on_relational_constraints(relational_constraints):
    variables = declarations(relational_constraints)
    spec = Spec(variables, relational_constraints, (),
                [Stage("All", [v.name for v in variables])])
    start = time.perf_counter()
    engine = Engine(spec)
    built = time.perf_counter() - start
    assert engine.consistent({}) is True
    # One constraint, "MOM6 grid dimensions too small.", is nonlinear (a product of the grid
    # dimensions); the solver still decides every option
    names = [v.name for v in variables if not isinstance(v, NumericVar)]
    start = time.perf_counter()
    validities = engine.validities({}, names)
    seconds = time.perf_counter() - start
    assert all(answer is not None for v in validities.values() for answer in v.values())
    options = sum(len(v) for v in validities.values())
    print(f"\nEngine built in {built:.2f} s; validities of {len(names)} variables "
          f"({options} options) in {seconds:.2f} s")
