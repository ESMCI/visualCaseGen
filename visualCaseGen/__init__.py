"""visualCaseGen: a GUI that guides users through the configuration of CESM cases.

GUI(engine=...) returns a GUI on a configuration engine: GUI() and GUI(engine="legacy") the
GUI of the ConfigVars, and GUI(engine="kernel") the GUI of a kernel session (see kernel_gui).
`from visualCaseGen import gui; gui` shows the default GUI, built when gui is first used, so
that importing a module of visualCaseGen builds no GUI.

The module of the ConfigVar GUI is also called gui (visualCaseGen/gui.py), and Python assigns a
submodule to its name in the package when it imports it. So gui is a property of the package,
which keeps the name for the GUI: `from visualCaseGen import gui` gives the GUI even after
`import visualCaseGen.gui` or GUI(). The module itself is sys.modules["visualCaseGen.gui"].
"""

import sys
import types


def GUI(engine="legacy", **kwargs):
    """Return a GUI on a configuration engine.

    Parameters
    ----------
    engine : str
        "legacy" (the default) or "kernel".
    kwargs : dict
        Parameters of the kernel GUI (see kernel_gui.KernelGUI).
    """
    if engine == "legacy":
        from visualCaseGen.gui import GUI as ConfigVarGUI
        return ConfigVarGUI(**kwargs)
    if engine == "kernel":
        from visualCaseGen.kernel_gui import KernelGUI
        return KernelGUI(**kwargs)
    raise ValueError(f"Unknown engine {engine!r}; expected 'legacy' or 'kernel'.")


class _Package(types.ModuleType):
    """The visualCaseGen package, whose name gui is the default GUI (see the description)."""

    @property
    def gui(self):
        """Return the default GUI, built when it is first used."""
        if self.__dict__.get("_gui") is None:
            self.__dict__["_gui"] = GUI()
        return self.__dict__["_gui"]

    @gui.setter
    def gui(self, value):
        """Keep a GUI assigned to the name; the import of the module gui assigns the module,
        which is left out."""
        if not isinstance(value, types.ModuleType):
            self.__dict__["_gui"] = value


sys.modules[__name__].__class__ = _Package
