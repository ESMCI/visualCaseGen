# This directory contains all CI tests for visualCaseGen toolkit.

1_unit: unit tests for testing single classes/modules.
2_integration: tests that include multiple classes/modules.
3_system: tests that check the entire visualCaseGen workflow, including case creation.
4_static: static checks to ensure that relational constraints and other specifications are ok.
5_kernel: tests for the ProConPy kernel. They do not use visualCaseGen or CESM data.

## Running the tests

Run the tests from the repository root. Tests that load CESM data need `CESMROOT` set to a
CESM sandbox. Without it, the tests in 2_integration and most tests in 4_static fail.

Full suite, except 3_system, which creates cases:

    CESMROOT=/path/to/cesm python -m pytest -q tests/4_static tests/2_integration tests/1_unit tests/5_kernel

Kernel tests only:

    python -m pytest -q tests/5_kernel

Add `--all` to include the tests marked slow.
