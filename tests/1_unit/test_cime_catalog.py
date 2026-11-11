"""Tests of the rule that drops resolution entries whose grids are not component grids."""

import pytest

from visualCaseGen.specs.cime_catalog import unknown_grids

#: Component grids for the tests.
KNOWN = frozenset({"0.9x1.25", "ais8", "gris4"})


@pytest.mark.parametrize("grids, unknown", [
    ({"atm": "0.9x1.25", "glc": "gris4"}, []),
    ({"atm": "0.9x1.25", "glc": "null"}, []),
    ({"glc": "ais8:gris4"}, []),
    ({"glc": "ais8:nosuch"}, ["glc ais8:nosuch"]),
    ({"glc": "ais8:"}, ["glc ais8:"]),
    ({"atm": "T85", "glc": "ais8:gris4"}, ["atm T85"]),
    ({"lnd": None}, ["lnd None"]),
    ({"lnd": ""}, ["lnd "]),
], ids=["known", "null", "joined", "joined with an unknown part", "empty part", "one unknown",
        "empty element", "empty text"])
def test_unknown_grids(grids, unknown):
    assert unknown_grids(grids, KNOWN, ":") == unknown
