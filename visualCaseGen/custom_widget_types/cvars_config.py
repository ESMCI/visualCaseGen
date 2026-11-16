"""The configuration held by the ConfigVars (cvars), as the read-only mapping that the case plan
and the tools of the custom grids read (see visualCaseGen.configuration)."""

from collections.abc import Mapping

from ProConPy.config_var import cvars


class CvarsConfig(Mapping):
    """The values of the ConfigVars, by name. A lookup reads the ConfigVar's value at that
    moment, so the mapping always agrees with cvars. A name with no ConfigVar raises KeyError,
    and get returns None for it."""

    def __getitem__(self, name):
        return cvars[name].value

    def __iter__(self):
        return iter(cvars)

    def __len__(self):
        return len(cvars)
