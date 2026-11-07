"""Views of a session.

session.views[name] returns the View of a variable. A view has:
 - value: read from the configuration (see session). Setting it assigns the variable. Setting
   it to None clears the variable.
 - options, valid_options, implied: answers from the engine for the user's choices.
 - observe: to update a display when the configuration changes. Observers do not change it.

There is one View class for all kinds of variables. What differs between kinds is the Codec,
i.e., the conversion between values and text (parsing user input, showing a value, joining the
elements of a SomeOf variable).

A StageView shows the status of a stage, computed from the configuration. Its buttons
confirm or revert the stage.

Views keep no state of their own other than widget handles, so two views of the same session
always agree.
"""


class View:
    """The view of one variable of a session."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


class Codec:
    """The conversion between values and text for one kind of variable."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError


class StageView:
    """The view of one stage of a session."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError
