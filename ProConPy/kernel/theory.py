"""Translates a spec into the encoding that the engine solves, i.e., the theory (Phi).

The theory is built once and does not change afterwards. It consists of:
 - a z3 constant for each OneOfVar, NumericVar and BoolVar. A OneOfVar, which the spec's
   formulas write as a string constant, is a bit-vector here. A BoolVar is a z3 Boolean and
   needs no encoding.
 - a Boolean for each (variable, value) pair, which is true when the variable has that value.
   For a SomeOfVar, it is true when the value is in the subset. These Booleans are the whole
   encoding of a SomeOfVar, which the spec's formulas also write as a string constant.
 - the constraints written in this encoding.
 - the tables, each asserted as "if the guard holds, one of the rows holds".
 - a name for each constraint and table, so that the engine can explain an invalid option.

The finite constraints and the numeric constraints are kept as two separate sets, because the
engine checks them with different solvers. The string constants of the spec's formulas only
name variables; the z3 constants of the encoding exist only here.
"""


class Theory:
    """The encoding of a spec that the engine solves."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError
