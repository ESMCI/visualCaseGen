import logging
from ipywidgets import HBox, VBox, Button, Output

from ProConPy.out_handler import handler as owh
from ProConPy.config_var import cvars
from ProConPy.dialog import alert_warning
from visualCaseGen.custom_widget_types.cvars_config import CvarsConfig
from visualCaseGen.tools import ww3_input

logger = logging.getLogger("\t" + __name__.split(".")[-1])


class WW3InputGenerator(VBox):
    """Widget to generate the WW3 grid-preprocessor input files from a custom ocean grid.

    When the user opts to use the newly created custom ocean grid as the wave grid (WW3), this
    widget reconstructs the mom6_forge Grid/Topo from the already-saved ocean grid files and
    writes the WW3 ``*.inp`` files into the custom grid's ``wav`` directory. Those files are
    later copied into the case RUNDIR by the case creator."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        self._btn_generate = Button(
            description="Generate WW3 input files",
            button_style="success",
            tooltip="Reconstruct the custom ocean grid and write the WW3 grid-preprocessor input files.",
            layout={"width": "260px", "align_self": "center", "margin": "10px"},
        )
        self._btn_generate.on_click(self.on_btn_generate_clicked)

        self._out = Output()

        self.children = [
            HBox([self._btn_generate], layout={"justify_content": "center"}),
            self._out,
        ]

        # Reset the status when the wave grid mode changes.
        cvars["WAV_GRID_MODE"].observe(self.reset, names="value", type="change")

    @property
    def disabled(self):
        return super().disabled

    @disabled.setter
    def disabled(self, value):
        self._btn_generate.disabled = value

    def reset(self, change=None):
        """Reset the widget output and the WW3_INPUT_STATUS variable."""
        self._out.clear_output()
        cvars["WW3_INPUT_STATUS"].value = None

    @owh.out.capture()
    def on_btn_generate_clicked(self, b):
        """Reconstruct the custom ocean grid/topography and write the WW3 input files."""
        cvars["WW3_INPUT_STATUS"].value = None
        self._out.clear_output()

        try:
            # Disable the widget while the generator runs.
            self.disabled = True
            with self._out:
                message = ww3_input.generate(CvarsConfig())
                print(message)
            cvars["WW3_INPUT_STATUS"].value = "Complete"
        except ww3_input.InputsMissing as e:
            alert_warning(str(e))
            self.disabled = False
        except Exception as e:
            alert_warning(f"An error occurred while generating the WW3 input files: {e}")
            self.disabled = False
