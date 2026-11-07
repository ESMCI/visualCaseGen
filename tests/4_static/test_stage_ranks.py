"""Ranks of stages in the alternatives of a guard (csp.rank_bound_alternatives).

R2 of the formal model: a stage that follows another on some path has a higher rank. The original
rank computation emits "current stage < true next stage" for each stage, which bounds the first
alternative of a guard from below (its first stage is the parent's true next stage) but not the
later alternatives, which are bounded only by their guard's variables. With a long later
alternative, minimizing the maximum rank then gives its first stage the parent's rank. On the
CESM tree of v1.1-candidate the mesh-mask stage gets rank 5 after a stage of rank 16.

Each test asserts the original behaviour for the default and the corrected one for the switch.
"""
import pytest
from ProConPy.config_var import ConfigVar, cvars
from ProConPy.config_var_str import ConfigVarStr
from ProConPy.stage import Stage, Guard
from ProConPy.csp_solver import csp


class _FakeStageWidget:
    def __init__(self):
        self._stage = None

    @property
    def stage(self):
        return self._stage

    @stage.setter
    def stage(self, value):
        self._stage = value

    def add_child_stages(self, first_child=None):
        pass

    def remove_child_stages(self):
        pass


def _stage(title, var, parent=None):
    return Stage(title, title, widget=_FakeStageWidget(), varlist=[var], parent=parent,
                 auto_set_valid_option=False)


def _build():
    """S0(y); P(x) with guards y=a -> A(a1) and y=b -> B1(b1) B2(b2) B3(b3); then Q(q)."""
    ConfigVar.reboot()
    Stage.reboot()
    y, x, a1, b1, b2, b3, q = (ConfigVarStr(n) for n in ("y", "x", "a1", "b1", "b2", "b3", "q"))
    s0 = _stage("S0", y)
    p = _stage("P", x)
    ga = Guard("ga", parent=p, branch_condition=y == "a")
    _stage("A", a1, parent=ga)
    gb = Guard("gb", parent=p, branch_condition=y == "b")
    sb1 = _stage("B1", b1, parent=gb)
    _stage("B2", b2, parent=gb)
    _stage("B3", b3, parent=gb)
    _stage("Q", q)
    for v in (y, x, a1, b1, b2, b3, q):
        v.options = ["a", "b"]
    csp.initialize(cvars, {}, Stage.first())
    return y, x, a1, b1, b2, b3, q


@pytest.mark.parametrize("rank_bound_alternatives", [False, True])
def test_second_alternative_follows_parent_stage(rank_bound_alternatives):
    saved = csp.rank_bound_alternatives
    csp.rank_bound_alternatives = rank_bound_alternatives
    try:
        y, x, a1, b1, b2, b3, q = _build()
    finally:
        csp.rank_bound_alternatives = saved
    # R2 holds on the first alternative and along the sequence either way.
    assert y.rank < x.rank < a1.rank < q.rank
    assert b1.rank < b2.rank < b3.rank < q.rank
    if rank_bound_alternatives:
        assert x.rank < b1.rank  # R2 on the second alternative
    else:
        # Original: B1 is bounded only by its guard variable y, and minimizing the maximum rank
        # pushes the long alternative down to the parent's rank, violating R2.
        assert b1.rank == x.rank
