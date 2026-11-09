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
    # The product of the grid dimensions is nonlinear integer arithmetic
    messages = {c.name: c.message for c in relational_constraints}
    assert {messages[name] for _, name in engine.undecided} == {
        "MOM6 grid dimensions too small."}
    names = [v.name for v in variables if not isinstance(v, NumericVar)]
    start = time.perf_counter()
    rows = engine.rows({}, names)
    seconds = time.perf_counter() - start
    assert all(answer is not None for row in rows.values() for answer in row.values())
    options = sum(len(row) for row in rows.values())
    print(f"\nEngine built in {built:.2f} s; rows of {len(names)} variables ({options} options) "
          f"in {seconds:.2f} s")
