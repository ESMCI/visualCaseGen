"""The ProConPy kernel: a configuration engine.

The kernel consists of:
 - a single, immutable theory (Phi), i.e., the named formulas that the spec defines.
 - a mutable state (sigma), i.e., the user's choices.
 - the configuration, i.e., the user's choices, the values that stage policies set, and the
   implied values of the variables of skipped stages, derived from (Phi, sigma).
 - derived views computed from (Phi, sigma) and shown to the user.

Modules, in dependency order:

    spec      declarations: variables, constraints, tables, stage grammar
    _encoding the theory rewritten for the solver (private, used by the engine)
    engine    queries on (Phi, sigma)
    session   sigma, the transitions, the walk over the stage grammar, startup checks
    views     views of a session for the widgets and external clients
"""
