"""Tests for the kernel package: its modules import, it holds no module-level state, and,
with the frontends' toolkit-free modules, it loads no other package of the repository and no
user-interface library."""

import importlib
import subprocess
import sys
import types
from pathlib import Path

import pytest

import ProConPy.kernel

KERNEL_MODULES = ["spec", "_encoding", "engine", "session", "views"]


@pytest.mark.parametrize("name", KERNEL_MODULES)
def test_kernel_module_imports(name):
    module = importlib.import_module(f"ProConPy.kernel.{name}")
    assert module.__doc__ and module.__doc__.strip(), f"Module {name} has no docstring."


def test_kernel_package_has_no_module_state():
    public = {
        name: value
        for name, value in vars(ProConPy.kernel).items()
        if not name.startswith("_")
    }
    assert all(isinstance(value, types.ModuleType) for value in public.values()), public


def test_kernel_loads_no_other_package():
    """The kernel, a session and its displays, the frontends' modules but the ipywidgets
    adapter, a controller's screen in text, and the tests' model of the frontends load no
    other package of the repository and no user-interface library."""
    repo_root = Path(__file__).resolve().parents[2]
    packages = {p.name for p in repo_root.iterdir() if (p / "__init__.py").is_file()}
    imports = "; ".join(f"import ProConPy.kernel.{name}" for name in KERNEL_MODULES)
    frontends = ("from ProConPy.frontends import controller, log, screen, startup, text, "
                 "theme, tools; import tests.frontend_model")
    session = ("from ProConPy.kernel.spec import OneOfVar, Spec, Stage; "
               "s = ProConPy.kernel.session.Session(Spec([OneOfVar('x', ('a', 'b'))], [], [], "
               "[Stage('S', ['x'])])); s.views['x'].display(); s.stage_views['S'].display(); "
               "text.render(controller.Controller(s).screen())")
    code = f"import sys; {imports}; {frontends}; {session}; print(' '.join(sys.modules))"
    result = subprocess.run([sys.executable, "-c", code], cwd=repo_root, capture_output=True,
                            text=True, check=True)
    loaded = {name.split(".")[0] for name in result.stdout.split()}
    assert {"ProConPy", "tests"} <= packages and loaded & packages == {"ProConPy", "tests"}
    libraries = {"ipywidgets", "traitlets", "IPython", "ipykernel", "textual", "rich", "tkinter",
                 "PyQt5", "PyQt6", "PySide6"}
    assert not loaded & libraries
