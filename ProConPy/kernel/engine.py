"""Queries on the theory (Phi) and a partial assignment (sigma).

The engine answers the following queries:
 - valid: can variable x take value o, given the rest of the assignment?
 - implied: which variables have exactly one valid value?
 - rows: the valid values of several variables at once.
 - consistent: is the assignment satisfiable with the theory?
 - explain: why is value o invalid for variable x? The answer is a set of constraint
   and table names

The engine runs in its own z3 context and uses two solvers: a fast solver for the finite
constraints, and a general solver for queries that involve an assigned numeric variable. The
assignment is passed to the solvers as assumptions, so the solvers hold no assignment state.
"""


class Engine:
    """Answers queries on a theory, in its own z3 context."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError
