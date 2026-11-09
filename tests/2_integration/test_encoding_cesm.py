"""Tests that the kernel encodes the relational constraints with no atom kept as written."""

import time

import z3

from ProConPy.kernel._encoding import encode
from ProConPy.kernel.spec import Spec, Stage
from test_spec_constraints import declarations, relational_constraints  # noqa: F401


def test_relational_constraints_encode_without_strings(relational_constraints):
    variables = declarations(relational_constraints)
    spec = Spec(variables, relational_constraints, (),
                [Stage("All", [v.name for v in variables])])
    start = time.perf_counter()
    encoding = encode(spec, z3.Context())
    seconds = time.perf_counter() - start
    print(f"\nEncoded {len(spec.assertions())} assertions in {seconds:.2f} s")
    assert encoding.kept == ()
    assert len(encoding.assertions) == len(spec.assertions())
