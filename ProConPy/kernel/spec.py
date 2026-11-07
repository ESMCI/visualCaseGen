"""Declarations of a configuration problem.

A spec is plain data consisting of:
 - variables, each of one kind:
    - OneOf: takes exactly one value from a fixed list.
    - SomeOf: takes any subset of a fixed list, e.g., a set of optional features.
    - Numeric: an integer or a real with optional bounds.
    - External: a free-form value, such as a path, that the solver does not see.
   A variable of any kind can declare a default value and a label, i.e., a descriptive name.
 - constraints, i.e., named formulas over the variables, each with an associated error message.
 - tables, i.e., named lists of value combinations that are allowed together.
 - a pipeline of stages, i.e., the order in which the user is asked about the variables.

A constraint formula is written with the kernel's expression builder, or as a z3 expression over
string constants named after the variables.

A pipeline is a list of nodes that are visited in order. There are three node types:
 - Stage(name, variables, policy): a group of variables that the user sets together. This is
   the only node type that holds variables.
 - When(guard, pipeline): a pipeline that is entered when its guard holds and skipped
   otherwise.
 - Choice(whens): a group of at least two Whens, exactly one of which holds. A Choice is
   visited like the list of its Whens. What it adds is a check: the guards of its Whens must
   exclude each other and cover all cases.
Since When and Choice contain pipelines, a pipeline is a tree whose leaves are stages. In
grammar form:

    pipeline ::= [ (stage | when | choice), ... ]
    stage    ::= Stage(name, variables, policy)
    when     ::= When(guard, pipeline)
    choice   ::= Choice([when, when, ...])

Guards use only variables of earlier stages. The guards of the Whens in a Choice use only
variables of stages before the Choice.

The policy of a stage is a set of zero or more of these words (see session):
 - require-confirm: the stage stays active until the user confirms it.
 - apply-defaults: when the stage becomes active, its variables get their default values, if
   those values are valid.
 - skip-if-implied: when each of the stage's remaining variables has exactly one valid value,
   the variables get those values and the stage completes without stopping.

A Spec carries out several checks when it is created:
 - stages do not share variables,
 - all names are known,
 - every Choice has at least two Whens,
 - guards use known variables.
 
Checks that need a solver, e.g., if the guards of a Choice cover all cases, are done by the session.
"""


# Variables


class OneOf:
    """A variable that takes exactly one value from a fixed list."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


class SomeOf:
    """A variable that takes any subset of a fixed list."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


class Numeric:
    """An integer or real variable with optional bounds."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


class External:
    """A free-form value that the solver does not see, such as a path or a name."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


# Constraints and tables


class Constraint:
    """A named formula with an error message."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


class Table:
    """A named list of allowed value combinations, with a guard and a source."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


# Stage grammar


class Stage:
    """A group of variables that the user sets together, with a policy."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


class When:
    """A pipeline that is entered when its guard holds and skipped otherwise."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


class Choice:
    """A group of Whens, exactly one of which holds."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


# The whole specification


class Spec:
    """Variables, constraints, tables and pipeline, checked when created."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError
