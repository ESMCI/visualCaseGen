"""The session: the user's choices (sigma), the configuration and the stage pipeline.

A session owns its spec, engine, the user's choices and views. There is no
module-level or class-level state, so several sessions can exist in one process.

The session's state is the user's choices (sigma): the values the user has set, and a
confirmation for each stage with the require-confirm policy. The configuration (sigma-bar) is
the user's choices, the values that stage policies set, and the implied values of the
variables of skipped stages. It is derived after every transition (see Settling below).

The user's choices change only through four transitions:
 - assign(x, o): set variable x of the active stage to value o, if the engine shows o as
   valid. Otherwise assign refuses it: for an invalid o, with an explanation; for an o the
   engine cannot decide, with a message that says so and no explanation.
 - clear(x): unset variable x of the active stage.
 - revert(stage): unset the variables and confirmations of the stage and of all stages after it.
 - confirm(stage): mark the stage as confirmed.
To change a variable of an earlier stage, the user reverts to that stage first. Since assign
accepts only values the engine shows as valid, the theory and the user's choices always remain
satisfiable together.

The traversal of the pipeline uses the configuration and works as follows:
 - A When is entered into only if its guard holds, and skipped otherwise.
 - A Choice is visited like the list of its Whens. The startup check guarantees that exactly
   one of their guards holds.
 - A stage is open if one of its variables is unassigned, or if it has the require-confirm
   policy and is not confirmed. The traversal stops at the first open (active) stage.
Guards are evaluated in their normalized form (see spec): the values are substituted and the
result simplified, and a solver check on the guard decides what simplifying leaves open. Values
are available because a guard uses only variables of earlier stages, and each of those has a
value when the traversal reaches the guard: it is assigned in a closed stage, or its stage was
skipped and settling sets its implied value at the guard. The session checks when it is
created that such a value is always implied.

Stage policies:
 - require-confirm: wait for the user to confirm the stage.
 - apply-defaults: set each unassigned variable of the stage to its default value, if that
   value is valid given the values set so far. Defaults are checked one at a time, in the
   order of the variables.
 - skip-if-implied: if each unassigned variable of the stage is implied, set it to its implied
   value, so that the traversal does not stop at the stage. Without this policy, the user
   accepts an implied value by assigning it.

Settling:
After every transition, the session settles, i.e., it derives the configuration from the user's
choices in a single traversal that starts from the user's choices:
 - at each stage it reaches, it applies the stage's policies. If the stage is still open, the
   traversal stops there: this is the active stage.
 - at each guard, it sets every unassigned variable of the guard to its implied value.
 - at the end, it sets the implied values of the remaining variables of skipped stages.
Within settling, "valid" and "implied" refer to the values set so far. Settling sets only valid
values, so the theory and the configuration remain satisfiable together. The active stage is
computed this way after every transition, not stored. An implementation may cache it, as long
as the result is the same.
As a result of settling:
 - a derived value never outlives the user's choices it was derived from, because settling
   starts from the user's choices every time.
 - to replace a default, the user assigns a different value, or reverts to its stage.
 - the variables of a skipped stage are never asked. They get values only when the user's
   choices imply them, e.g., the variables that a table determines from a single choice made
   in another branch.

Queries:
The solver cannot tell a chosen value from a derived one, so the session decides what to pass
to it. A query about variable x assumes the configuration of the stages before the stage of x,
as well as the user's other choices in the stage of x. It assumes nothing derived in the stage
of x or later, which may depend on the old value of x. As a result:
 - a derived value that depended on the old value of x does not restrict the new value.
 - a value of an earlier stage restricts later choices, whether the user chose it or it was
   derived, and an explanation may name it.

When a session is created, it checks the pipeline with the solver:
 - the guards of the Whens in each Choice exclude each other and cover all cases.
 - every stage can be reached.
 - every variable of a guard whose stage may be skipped is determined by the variables of the
   closed stages before the guard.
The spec has already checked that guards use only variables of earlier stages.

Views are notified through a single "state changed" event.
"""


class Session:
    """The user's choices for a spec, the derived configuration, transitions and walk."""

    def __init__(self, *args, **kwargs):
        raise NotImplementedError
