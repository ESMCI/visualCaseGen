"""The catalog compiler: CIME's compset regexes and default-grid rules as z3 formulas.

CIME matches a regex against the long name of a compset, i.e., text such as
"2000_CAM60_CLM50%SP_CICE%PRES_DOCN%DOM_MOSART_SGLC_SWAV". In the kernel, a compset is not text
but the values of variables. So the long name is described as a sequence of parts, and each
part as a list of alternatives. An alternative is a pair of a text and a formula, and exactly
one alternative of each part holds. For example, the part for the land physics has the
alternative ("_CLM50", COMP_LND_PHYS == "CLM50"), and the part for the land option SP has the
alternatives ("", Not(Has(COMP_LND_OPTION, "SP"))) and ("%SP", Has(COMP_LND_OPTION, "SP")).

The compiler consists of:
 - search(regex, parts): the formula that holds when re.search(regex, text) holds, for the text
   that the parts give.
 - resolved(variable, rules, explicit, blank): the formula that a variable takes the value that
   CIME's rules give, e.g., the default grids of a resolution.
 - first_holding(conditions) and last_holding(conditions): for each condition, the formula that
   it is the first, or the last, one that holds.

A regex must consist of branches joined by "|", each branch of literal fragments joined by
".+", e.g., "_CAM.+_DOCN%DOM|_DATM". Any other regex raises a ValueError.
"""

import z3
from z3 import z3core

#: Characters that make a regex fragment more than a literal.
_SPECIAL = frozenset(".^$*+?{}[]()\\|")


def branches(regex):
    """Return the branches of a regex, each as the list of its literal fragments.

    For example, "_CAM.+_DOCN|_DATM" gives [["_CAM", "_DOCN"], ["_DATM"]].

    Parameters
    ----------
    regex : str
        Branches joined by "|", each of literal fragments joined by ".+".
    """
    result = []
    for branch in regex.split("|"):
        fragments = branch.split(".+")
        for fragment in fragments:
            special = sorted(set(fragment) & _SPECIAL)
            if special:
                raise ValueError(f"The regex {regex!r} is not made of literals joined by '.+' "
                                 f"and '|': its fragment {fragment!r} uses {special}.")
        result.append(fragments)
    return result


def _failure(fragment):
    """Return the failure function of a fragment, i.e., for each prefix of the fragment, the
    length of its longest proper prefix that is also its suffix."""
    failure = [0] * len(fragment)
    k = 0
    for i in range(1, len(fragment)):
        while k and fragment[i] != fragment[k]:
            k = failure[k - 1]
        if fragment[i] == fragment[k]:
            k += 1
        failure[i] = k
    return failure


class _Matcher:
    """A matcher for one branch of a regex, i.e., fragments joined by ".+", anywhere in a
    text. It reads the text one character at a time.

    A state is (j, k, gap): fragment j is being looked for, its first k characters are matched,
    and gap is true when the character that ".+" requires before fragment j is still to be
    read. The state ACCEPT means that the text matches.
    """

    ACCEPT = ("accept",)

    def __init__(self, fragments):
        self.fragments = fragments
        self.failures = [_failure(f) for f in fragments]

    def start(self):
        """Return the state before the first character."""
        return self._settle((0, 0, False))

    def _settle(self, state):
        """Return the state after the empty fragments that the state is looking for."""
        if state == self.ACCEPT:
            return state
        j, k, gap = state
        # An empty fragment is found at once, without reading a character
        while not gap and k == 0 and len(self.fragments[j]) == 0:
            j += 1
            if j == len(self.fragments):
                return self.ACCEPT
            gap = True
        return (j, k, gap)

    def step(self, state, character):
        """Return the state after reading one character."""
        if state == self.ACCEPT:
            return state
        j, k, gap = state
        if gap:
            return self._settle((j, 0, False))
        fragment, failure = self.fragments[j], self.failures[j]
        while k and character != fragment[k]:
            k = failure[k - 1]
        if character == fragment[k]:
            k += 1
        if k < len(fragment):
            return (j, k, False)
        j += 1
        if j == len(self.fragments):
            return self.ACCEPT
        return self._settle((j, 0, True))

    def run(self, state, text):
        """Return the state after reading a text."""
        for character in text:
            if state == self.ACCEPT:
                break
            state = self.step(state, character)
        return state


def _is_true(formula):
    """Return True if a Boolean formula is the literal true.

    This is z3.is_true through z3's low-level API, which is several times faster.
    """
    return z3core.Z3_get_bool_value(formula.ctx_ref(), formula.as_ast()) == z3.Z3_L_TRUE


def _is_false(formula):
    """Return True if a Boolean formula is the literal false, as _is_true does for true."""
    return z3core.Z3_get_bool_value(formula.ctx_ref(), formula.as_ast()) == z3.Z3_L_FALSE


def _or(formulas):
    """Return the Or of formulas, leaving out the false ones."""
    formulas = [f for f in formulas if not _is_false(f)]
    if any(_is_true(f) for f in formulas):
        return z3.BoolVal(True)
    if not formulas:
        return z3.BoolVal(False)
    return formulas[0] if len(formulas) == 1 else z3.Or(formulas)


def _and(a, b):
    """Return the And of two formulas, leaving out a true one."""
    if _is_false(a) or _is_false(b):
        return z3.BoolVal(False)
    if _is_true(a):
        return b
    if _is_true(b):
        return a
    return z3.And(a, b)


def _next_characters(parts):
    """Return, for the position before each part and for the end, the characters that can come
    next in a text. The end of the text is None."""
    result = [None] * (len(parts) + 1)
    result[-1] = frozenset({None})
    for i in range(len(parts) - 1, -1, -1):
        texts = [text for text, _ in parts[i]]
        first = {text[0] for text in texts if text}
        if "" in texts:
            first |= result[i + 1]
        result[i] = frozenset(first)
    return result


def search(regex, parts):
    """Return the formula that holds when re.search(regex, text) holds, for the text that the
    parts give.

    The matcher of each branch of the regex reads the parts in order. Before each part,
    every state the matcher can be in has a formula, i.e., the condition under which the
    alternatives chosen so far bring the matcher to that state. Reading a part, each state
    moves on with the text of each alternative of the part. The new state's formula is the Or,
    over the states and alternatives that lead to it, of the old state's formula and the
    alternative's formula. The text matches when the matcher ends in ACCEPT. Two shortcuts keep
    the formulas small:
     - states that move alike on every character that can come next are one state.
     - when all alternatives of a part lead from a state to the same state, the part does not
       matter there, and the old state's formula is used as it is.

    Parameters
    ----------
    regex : str
        Branches joined by "|", each of literal fragments joined by ".+".
    parts : list of list of (str, z3.BoolRef)
        The parts of the text, each a list of alternatives, exactly one of which holds.
    """
    nexts = _next_characters(parts)
    results = []
    for fragments in branches(regex):
        matcher = _Matcher(fragments)
        states = {matcher.start(): z3.BoolVal(True)}
        for i, part in enumerate(parts):
            groups = {}
            for state, formula in states.items():
                for j, (text, _) in enumerate(part):
                    target = matcher.run(state, text)
                    if target == matcher.ACCEPT:
                        key = target
                    else:
                        # The states that the target moves to on each possible next character
                        key = tuple(sorted((c, matcher.step(target, c))
                                           for c in nexts[i + 1] if c is not None))
                    group = groups.setdefault(key, ({}, set()))
                    group[0].setdefault(state, []).append(j)
                    group[1].add(target)
            new = {}
            for sources, targets in groups.values():
                terms = []
                for state, chosen in sources.items():
                    if len(chosen) == len(part):
                        terms.append(states[state])
                    else:
                        terms.append(_and(states[state], _or([part[j][1] for j in chosen])))
                formula = _or(terms)
                if not _is_false(formula):
                    new[min(targets, key=repr)] = formula
            states = new
        results.append(states.get(matcher.ACCEPT, z3.BoolVal(False)))
    return _or(results)


def first_holding(conditions):
    """Return, for each condition, the formula that it is the first one that holds.

    For example, [a, b, c] gives [a, And(b, Not(a)), And(c, Not(a), Not(b))].
    """
    result = []
    for i, condition in enumerate(conditions):
        earlier = [z3.Not(c) for c in conditions[:i]]
        result.append(z3.And([condition] + earlier) if earlier else condition)
    return result


def last_holding(conditions):
    """Return, for each condition, the formula that it is the last one that holds.

    For example, [a, b, c] gives [And(a, Not(b), Not(c)), And(b, Not(c)), c].
    """
    result = []
    for i, condition in enumerate(conditions):
        later = [z3.Not(c) for c in conditions[i + 1:]]
        result.append(z3.And([condition] + later) if later else condition)
    return result


def blank_wins(rules, blank):
    """Return the formula that the last rule that holds gives the blank value.

    Parameters
    ----------
    rules : list of (z3.BoolRef, value)
        The rules in order, each a condition and the value it gives.
    blank : value
        The value that stands for no value, e.g., "null".
    """
    rules = [(c, v) for c, v in rules if not _is_false(c)]
    lasts = last_holding([c for c, _ in rules])
    return _or([last for (_, value), last in zip(rules, lasts) if value == blank])


def resolved(variable, rules, explicit, blank):
    """Return the formula that a variable takes the value that the rules give.

    The rules are read in order, and the last rule whose condition holds gives the value. An
    explicit value replaces it, unless that value is blank. With no explicit value and no rule
    holding, the value is blank. For example, with the rules [(a, "x"), (b, "null")] and no
    explicit value, the formula is If(b, v == "null", If(a, v == "x", v == "null")), and with
    the explicit value "y" it is If(b, v == "null", v == "y").

    Parameters
    ----------
    variable : z3.ExprRef
        The variable that takes the value.
    rules : list of (z3.BoolRef, value)
        The rules in order, each a condition and the value it gives.
    explicit : value or None
        The value that replaces the rules' value, if any.
    blank : value
        The value that stands for no value, e.g., "null".
    """
    rules = [(c, v) for c, v in rules if not _is_false(c)]
    if explicit is not None:
        wins = blank_wins(rules, blank)
        if _is_false(wins):
            return variable == explicit
        return z3.If(wins, variable == blank, variable == explicit)
    formula = variable == blank
    for condition, value in rules:
        formula = z3.If(condition, variable == value, formula)
    return formula
