"""Tests for the kernel package: its modules import, and it holds no module-level state."""

import importlib
import types

import pytest

import ProConPy.kernel

KERNEL_MODULES = ["spec", "theory", "engine", "session", "views"]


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
