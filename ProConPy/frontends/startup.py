"""The startup of a session, as named phases that run in order.

An application gives the phases, e.g., reading its catalogs, building the spec, encoding it
and running the startup checks. Each phase is a function of the results so far, a dict that
it adds to. The last phase returns the session. A Startup runs the phases one at a time,
times each, and stops at the first that raises, keeping its name, its message and its
traceback, so a frontend can show which phase failed and why.
"""

import time
import traceback

from .screen import Phase, StartupPanel


class Startup:
    """The phases that start a session."""

    def __init__(self, phases):
        """Create the startup.

        Parameters
        ----------
        phases : sequence of (str, callable)
            The name of each phase and its function. A function takes the dict of results so
            far and adds to it. The session must be in results["session"] at the end.
        """
        self.phases = tuple(phases)
        self.results = {}
        #: The name of the phase that failed, or None, with its message and traceback.
        self.failed, self.message, self.details = None, "", None
        #: Each phase as the startup panel shows it, by name.
        self._shown = {name: Phase(name) for name, _ in self.phases}

    def run(self, progress=None):
        """Run the phases in order, and return the session, or None if a phase failed.

        Parameters
        ----------
        progress : callable, optional
            Called with no argument before each phase and after the last one, e.g., to show
            the startup panel as it runs.
        """
        self.results, self.failed, self.message, self.details = {}, None, "", None
        self._shown = {name: Phase(name) for name, _ in self.phases}
        for name, function in self.phases:
            self._shown[name] = Phase(name, state="running")
            if progress is not None:
                progress()
            start = time.perf_counter()
            try:
                function(self.results)
            except Exception as error:
                self._shown[name] = Phase(name, time.perf_counter() - start, "failed")
                self.failed = name
                self.message = f"{type(error).__name__}: {error}"
                self.details = traceback.format_exc()
                if progress is not None:
                    progress()
                return None
            self._shown[name] = Phase(name, time.perf_counter() - start, "done")
        if progress is not None:
            progress()
        return self.results.get("session")

    def panel(self):
        """Return the startup panel of the phases so far."""
        return StartupPanel(tuple(self._shown.values()), self.failed, self.message,
                            self.details)
