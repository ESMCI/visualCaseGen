"""Compiles a spec into z3 formulas, i.e., the theory (Phi).

The theory is built once and does not change afterwards. It consists of:
 - a z3 constant for each OneOf and Numeric variable. OneOf variables are encoded as
   bit-vectors.
 - a Boolean for each (variable, value) pair, which is true when the variable has that value.
   For a SomeOf variable, it is true when the value is in the subset.
 - the constraints, rewritten in this encoding. 
 - the tables, each asserted as "if the guard holds, one of the rows holds".
 - a name for each constraint and table, so that the engine can explain an invalid option.

The finite constraints and the numeric constraints are kept as two separate sets, because the
engine checks them with different solvers. The z3 constants of a spec exist only here.
"""


class Theory:
    """The z3 formulas compiled from a spec."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError
