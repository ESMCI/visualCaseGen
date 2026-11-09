"""Tests for the kernel package: its modules import, it holds no module-level state, and it
loads no other package of the repository."""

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


def test_kernel_loads_no_other_repository_package():
    repo_root = Path(__file__).resolve().parents[2]
    packages = {p.name for p in repo_root.iterdir() if (p / "__init__.py").is_file()}
    imports = "; ".join(f"import ProConPy.kernel.{name}" for name in KERNEL_MODULES)
    code = f"import sys; {imports}; print(' '.join(sys.modules))"
    result = subprocess.run([sys.executable, "-c", code], cwd=repo_root, capture_output=True,
                            text=True, check=True)
    loaded = {name.split(".")[0] for name in result.stdout.split()}
    assert "ProConPy" in packages and loaded & packages == {"ProConPy"}
