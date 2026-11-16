import os
import logging
from ipywidgets import VBox, Button, Output
import subprocess
import time

from ProConPy.out_handler import handler as owh
from ProConPy.stage import Stage
from ProConPy.config_var import cvars
from ProConPy.dialog import alert_warning
from visualCaseGen.custom_widget_types.cvars_config import CvarsConfig
from visualCaseGen.tools.clm_modifiers import (
    FSURDAT_INPUTS, MATRIX_ROWS, MESH_MASK_INPUTS, executable, fsurdat_config, mesh_mask_config,
    prepare)


class ClmModifierLauncher(VBox):
    """A base class for CLM input modifier tool launchers, namely MeshMaskModifierLauncher
    and FsurdatModifierLauncher."""

    def __init__(self, tool_name, srcroot, required_vars, status_var, **kwargs):
        """Initialize the widget.

        Parameters
        ----------
        tool_name : str
            The name of the tool to be launched.
        srcroot : str
            The path to the CESM source root.
        required_vars : list
            A list of ConfigVar instances that must be set before running the tool.
        status_var : ConfigVar
            A ConfigVar instance to store the status of the tool.
        **kwargs
            Additional keyword arguments to pass to the VBox
        """

        super().__init__(**kwargs)

        # tool name must be a valid filename:
        assert not any(c in tool_name for c in r'\/:*?"<>| '), "Invalid tool name"

        self._tool_name = tool_name
        self._srcroot = srcroot
        self._required_vars = required_vars
        self._status_var = status_var

        # observe changes in the required variables
        for var in self._required_vars:
            var._widget.observe(
                self._on_required_var_change, names="_property_lock", type="change"
            )

        # Launch button
        self._btn_launch = Button(
            description=f"Run {self._tool_name}",
            button_style="success",
            layout={"width": "max-content", "margin": "10px", "align_self": "center"},
        )
        self._btn_launch.on_click(self._on_launch_clicked)

        self._out = Output()

        self.children = [
            self._btn_launch,
            self._out,
        ]

    @property
    def disabled(self):
        return super().disabled

    @disabled.setter
    def disabled(self, value):
        self._out.clear_output()
        self._btn_launch.disabled = value

    def _on_required_var_change(self, change):
        self._status_var.value = None
        self._out.clear_output()

    @owh.out.capture()
    def _on_launch_clicked(self, b):

        remaining_vars = [var.name for var in self._required_vars if var.value is None]

        if len(remaining_vars) > 0:
            alert_warning(
                f"The following variables must be set before running {self._tool_name}: {remaining_vars}"
            )
            return

        # clear the output widget and reset the status variable
        self._out.clear_output()
        self._status_var.value = None

        # the tool's config file and the file it generates, in the lnd folder of the
        # custom grid directory, which are created if needed
        config_file_path, modified_file_path = prepare(CvarsConfig(), self._tool_name)

        self._write_config(config_file_path, modified_file_path)
        success = self._run_tool(config_file_path, modified_file_path)

        if success:
            self._status_var.value = "success"

    def _write_config(self, config_file_path, modified_file_path):
        raise NotImplementedError  # must be implemented by subclasses

    def _run_tool(self, config_file_path, modified_file_path):

        # if an old file exists, remove it
        if modified_file_path.exists():
            modified_file_path.unlink()

        exe_path = executable(self._srcroot, self._tool_name)

        if not os.path.exists(exe_path):
            raise RuntimeError(f"Cannot find {self._tool_name} tool!")

        cmd = f"{exe_path} {config_file_path}"

        proc = subprocess.Popen(
            cmd,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )

        success = False

        with self._out:
            print(
                f"Running {self._tool_name}. This may take a while. visualCaseGen will "
                f"be unresponsive until the process is complete, and will automatically "
                f"proceed to the next stage when done.\n"
            )
            while proc.poll() is None:
                time.sleep(1)
                print(".", end="")

            stdout, stderr = proc.communicate()

            print(f"\nDone running {self._tool_name}.")
            if stdout:
                print(stdout)
            if stderr:
                if os.path.exists(modified_file_path):
                    print(
                        f"The {self._tool_name} tool has generated the file  {modified_file_path}"
                        "but the following warnings were issued:"
                    )
                    success = True
                else:
                    print(
                        f"The {self._tool_name} tool has failed to generate the file."
                    )
                print(stderr)
            elif os.path.exists(modified_file_path):
                print(
                    f"The {self._tool_name} tool has generated the file {modified_file_path}"
                )
                success = True

        return success


class MeshMaskModifierLauncher(ClmModifierLauncher):
    "A widget to execute the mesh mask modifier tool that comes with CESM."

    def __init__(self, srcroot, **kwargs):
        """Initialize the MeshMaskModifierLauncher widget.

        Parameters
        ----------
        srcroot : str
            The path to the CESM source root.
        **kwargs
            Additional keyword arguments to pass to the VBox
        """

        super().__init__(
            tool_name="mesh_mask_modifier",
            srcroot=srcroot,
            required_vars=[cvars[name] for name in MESH_MASK_INPUTS],
            status_var=cvars["MESH_MASK_MOD_STATUS"],
            **kwargs,
        )

    def _write_config(self, config_file_path, modified_file_path):

        with config_file_path.open("w") as f:
            f.write(mesh_mask_config(CvarsConfig(), modified_file_path))


class FsurdatModifierLauncher(ClmModifierLauncher):
    "A widget to execute the surface data modifier tool that comes with CESM."

    def __init__(self, srcroot, **kwargs):
        """Initialize the FsurdatModifierLauncher widget.

        Parameters
        ----------
        srcroot : str
            The path to the CESM source root.
        **kwargs
            Additional keyword arguments to pass to the VBox
        """

        super().__init__(
            tool_name="fsurdat_modifier",
            srcroot=srcroot,
            required_vars=[cvars[name] for name in FSURDAT_INPUTS],
            status_var=cvars["FSURDAT_MOD_STATUS"],
            **kwargs,
        )

    def _write_config(self, config_file_path, modified_file_path):

        matrix = cvars["FSURDAT_MATRIX"]._widget
        values = {row: [w.value for w in getattr(matrix, row)] for row, _ in MATRIX_ROWS}
        with config_file_path.open("w") as f:
            f.write(fsurdat_config(CvarsConfig(), modified_file_path, values))
