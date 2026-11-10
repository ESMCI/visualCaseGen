"""Tests of the catalog compiler on small texts, by comparison with re.search."""

import itertools
import random
import re

import pytest
import z3

from visualCaseGen.specs.catalog import (alternatives, blank_wins, first_holding, last_holding,
                                         resolved, search)


def parts_of(texts_per_part, name):
    """Return parts whose alternatives are the texts, each chosen by an integer constant."""
    constants = [z3.Int(f"{name}_{i}") for i in range(len(texts_per_part))]
    parts = [[(text, x == j) for j, text in enumerate(texts)]
             for x, texts in zip(constants, texts_per_part)]
    return constants, parts


def mismatches(regex, texts_per_part, name="p"):
    """Return the texts for which the compiled regex and re.search disagree."""
    constants, parts = parts_of(texts_per_part, name)
    formula = search(regex, parts)
    wrong = []
    for choice in itertools.product(*[range(len(t)) for t in texts_per_part]):
        text = "".join(t[j] for t, j in zip(texts_per_part, choice))
        result = z3.simplify(z3.substitute(formula, *[(x, z3.IntVal(j))
                                                      for x, j in zip(constants, choice)]))
        assert z3.is_true(result) or z3.is_false(result), (regex, text, result)
        if z3.is_true(result) != (re.search(regex, text) is not None):
            wrong.append(text)
    return wrong


def test_alternatives_are_literals_joined_by_gaps():
    assert alternatives("_CAM.+_DOCN|_DATM") == [["_CAM", "_DOCN"], ["_DATM"]]
    assert alternatives("a") == [["a"]]


@pytest.mark.parametrize("regex", ["^2000", "HIST[CE]?_", "_CAM.*_DOCN", "(_DATM|_DROF)",
                                   "CAM\\d"])
def test_other_regexes_are_rejected(regex):
    with pytest.raises(ValueError, match="not an alternation of literals"):
        alternatives(regex)


@pytest.mark.parametrize("regex", ["_CAM60", "_CAM.+%SCAM", "%SCAM|_DOCN", "_DOCN%DOM.+_SGLC",
                                   "CAM60%SCAM", "M.+M", "_DOCN%SAQUAP|DOCN%DAQUAP"])
def test_regexes_over_long_name_parts(regex):
    texts = [["2000", "HIST"], ["_CAM60", "_CAM50", "_DATM"], ["", "%SCAM"],
             ["_DOCN", "_MOM6"], ["", "%DOM"], ["", "%DAQUAP"], ["_SGLC"]]
    assert mismatches(regex, texts) == []


def test_an_alternative_that_cannot_match_adds_nothing():
    # No text has "SAQUAP", so only the second alternative can hold
    texts = [["_DOCN"], ["", "%DAQUAP"]]
    constants, parts = parts_of(texts, "q")
    formula = search("_DOCN%SAQUAP|DOCN%DAQUAP", parts)
    solver = z3.Solver()
    assert solver.check(formula != (constants[1] == 1)) == z3.unsat


def test_random_regexes_and_parts():
    rng = random.Random(1)

    def word(n):
        return "".join(rng.choice("ab_%") for _ in range(rng.randint(0, n)))

    for trial in range(300):
        texts = [list(dict.fromkeys(word(4) for _ in range(rng.randint(1, 3))))
                 for _ in range(rng.randint(1, 4))]
        regex = "|".join(".+".join(word(3) for _ in range(rng.randint(1, 3)))
                         for _ in range(rng.randint(1, 2)))
        assert mismatches(regex, texts, f"r{trial}") == [], regex


def truth_cases(conditions):
    """Yield each case of truth values of Boolean constants, as a substitution."""
    for values in itertools.product([False, True], repeat=len(conditions)):
        yield [(c, z3.BoolVal(b)) for c, b in zip(conditions, values)], values


def test_first_and_last_holding():
    conditions = [z3.Bool(n) for n in "abc"]
    for pairs, values in truth_cases(conditions):
        firsts = [z3.is_true(z3.simplify(z3.substitute(f, *pairs)))
                  for f in first_holding(conditions)]
        lasts = [z3.is_true(z3.simplify(z3.substitute(f, *pairs)))
                 for f in last_holding(conditions)]
        holding = [i for i, b in enumerate(values) if b]
        assert firsts == [bool(holding) and i == holding[0] for i in range(3)]
        assert lasts == [bool(holding) and i == holding[-1] for i in range(3)]


@pytest.mark.parametrize("explicit", [None, "y"])
def test_resolved_follows_the_last_rule_and_the_explicit_value(explicit):
    conditions = [z3.Bool(n) for n in "abc"]
    rules = [(conditions[0], "x"), (conditions[1], "null"), (conditions[2], "z")]
    v = z3.String("v")
    formula = resolved(v, rules, explicit, "null")
    for pairs, values in truth_cases(conditions):
        # The value that the last holding rule gives, or the blank value
        given = next((value for (_, value), b in zip(reversed(rules), reversed(values)) if b),
                     None)
        if explicit is not None and given != "null":
            expected = explicit
        else:
            expected = given or "null"
        result = z3.simplify(z3.substitute(formula, *pairs, (v, z3.StringVal(expected))))
        assert z3.is_true(result), (values, expected)
        nulls = z3.simplify(z3.substitute(blank_wins(rules, "null"), *pairs))
        assert z3.is_true(nulls) == (given == "null")
