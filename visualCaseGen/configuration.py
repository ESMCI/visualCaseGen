"""A configuration, i.e., what the case plan and the tools of a custom grid read, as a read-only
mapping by the names of the configuration variables, e.g., config["OCN_NX"].

A configuration gives each value in the form that the case plan and the tools read: a choice,
a path or a number as it is, a Boolean as the text "True" or "False", and a set of options as
its text, e.g., "SP%BGC". A name without a value gives None.

SessionConfig gives the configuration of a session of the CESM spec. It consists of:
 - the variables of the spec, from the session's configuration.
 - the derived names, i.e., COMPSET_LNAME and the grids of a custom grid, e.g., CUSTOM_OCN_GRID
   (see derived.names).
Each lookup reads the session at that moment. The values that the tools make, e.g., the case
creator's PROJECT and the attempt id of mom6_forge (MB_ATTEMPT_ID), are not in it: the
controller puts them in front of it (see Tool.provides and Controller.config).
"""

from collections.abc import Mapping

from ProConPy.kernel.spec import BoolVar, SomeOfVar
from visualCaseGen import derived


class SessionConfig(Mapping):
    """The configuration of a session (see the module's description)."""

    def __init__(self, session, catalog):
        """Create the configuration of a session.

        Parameters
        ----------
        session : Session
            A session of the CESM spec.
        catalog : Catalog
            CIME's catalogs, for the derived names.
        """
        self._session, self._catalog = session, catalog
        self._names = derived.names(session, catalog)

    def __getitem__(self, name):
        if name in self._names:
            return self._names[name]
        views = self._session.views
        if name not in views:
            raise KeyError(name)
        view = views[name]
        value = self._session.configuration.get(name)
        if value is None:
            return None
        if isinstance(view.variable, (BoolVar, SomeOfVar)):
            return view.codec.render(value)
        return value

    def __iter__(self):
        seen = set()
        for name in (*self._names, *self._session.views):
            if name not in seen:
                seen.add(name)
                yield name

    def __len__(self):
        return sum(1 for _ in self)

