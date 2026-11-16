from ipywidgets import HBox, VBox, Button, Output, Label

from ProConPy.out_handler import handler as owh
from ProConPy.config_var import cvars
from ProConPy.dialog import alert_warning
from visualCaseGen.custom_widget_types.cvars_config import CvarsConfig
from visualCaseGen.tools import runoff_map

class RunoffMappingGenerator(VBox):
    """Widget to generate runoff to ocean mapping for custom grids.
    The widget first checks if there exists a standard mapping between the selected
    runoff grid and the custom ocean grid. If not, it allows the user to generate
    a new mapping using the mom6_forge mapping module.
    """

    def __init__(self, cime, **kwargs):
        super().__init__(**kwargs)
        self.cime = cime

        self._btn_use_standard = Button(
            description="Use Standard Map",
            disabled=True,
            tooltip="Use the standard mapping files already available for the selected grids.",
        )
        self._btn_use_standard.on_click(self.on_btn_use_standard_clicked)

        self._btn_generate_new = Button(
            description="Generate New Map",
            disabled=False,
            tooltip="Generate a new mapping file using the mom6_forge mapping module.",
        )
        self._btn_generate_new.on_click(self.on_btn_generate_new_clicked)

        self._out = Output()

        self._btn_run_generate = Button(
            description="Run mapping generator",
            disabled=False,
            button_style="success",
            tooltip="Run the mapping generator with the specified parameters.",
            layout={"width": "260px", "align_self": "center"},
        )
        self._btn_run_generate.on_click(self.on_btn_run_generate_clicked)

        self._generate_new_dialog = VBox([
            cvars["ROF_OCN_MAPPING_RMAX"].widget,
            cvars["ROF_OCN_MAPPING_FOLD"].widget,
            self._btn_run_generate,
            self._out
        ],
        layout={"display": "none"}
        )

        self.children = [
            HBox([
                Label("Select mapping option:"),
                self._btn_use_standard,
                self._btn_generate_new
            ],
            layout={"justify_content": "center", "margin": "10px"}
            ),
            self._generate_new_dialog
        ]

        # Reset the widget when the runoff grid changes
        cvars["CUSTOM_ROF_GRID"].observe(self.reset, names='value', type='change')

    @property
    def disabled(self):
        return super().disabled

    @disabled.setter
    def disabled(self, value):
        self._btn_use_standard.disabled = value or not self.standard_map_exists()
        self._btn_generate_new.disabled = value
        for child in self._generate_new_dialog.children:
            child.disabled = value

    def reset(self, change):
        """Reset all widget children and auxiliary config variables. To be called
        when the runoff grid changes."""
        self._out.clear_output()
        self._generate_new_dialog.layout.display = "none"
        cvars["ROF_OCN_MAPPING_RMAX"].value = None
        cvars["ROF_OCN_MAPPING_FOLD"].value = None

    def standard_map_exists(self):
        """Check if there exists a standard mapping between the selected
        runoff grid and the custom ocean grid.
        """
        return runoff_map.standard_map_exists(CvarsConfig(), self.cime)

    @owh.out.capture()
    def on_btn_use_standard_clicked(self, b):
        """Handler for the 'Use Standard Map' button click event.
        Sets the ROF_OCN_MAPPING_STATUS variable to indicate that
        the standard mapping will be used.
        """

        if not self.standard_map_exists():
            alert_warning(
                "No standard mapping exists between the selected runoff grid "
                "and the custom ocean grid. Please generate a new mapping."
            )
            return

        self._out.clear_output()
        self._generate_new_dialog.layout.display = "none"
        cvars["ROF_OCN_MAPPING_STATUS"].value = "Standard"

    def on_btn_generate_new_clicked(self, b):
        """Handler for the 'Generate New Map' button click event.
        Sets the ROF_OCN_MAPPING_STATUS variable to indicate that
        a new mapping will be generated.
        """

        cvars["ROF_OCN_MAPPING_STATUS"].value = None
        self._out.clear_output()
        self._generate_new_dialog.layout.display = ""

        rmax = cvars["ROF_OCN_MAPPING_RMAX"].value
        fold = cvars["ROF_OCN_MAPPING_FOLD"].value

        # Suggest default values for RMAX and FOLD if not set
        if rmax is None and fold is None:
            suggested_rmax, suggested_fold = runoff_map.suggested_smoothing(
                CvarsConfig(), self.cime)

            cvars["ROF_OCN_MAPPING_RMAX"].value = suggested_rmax
            cvars["ROF_OCN_MAPPING_FOLD"].value = suggested_fold


    @owh.out.capture()
    def on_btn_run_generate_clicked(self, b):
        """Handler for the 'Run mapping generator' button click event.
        Runs the mapping generator with the specified parameters.
        """

        cvars["ROF_OCN_MAPPING_STATUS"].value = None
        self._out.clear_output()

        rmax = cvars["ROF_OCN_MAPPING_RMAX"].value
        if rmax is None:
            alert_warning("Please specify a valid RMAX value.")
            return

        fold = cvars["ROF_OCN_MAPPING_FOLD"].value
        if fold is None:
            alert_warning("Please specify a valid FOLD value.")
            return

        try:
            # disable the widget ahead of running the mapping generator
            self.disabled = True

            # Run the mapping generator
            with self._out:
                status = runoff_map.generate(CvarsConfig(), self.cime, rmax, fold)

            # Set the mapping status to CUSTOM after successful generation
            cvars["ROF_OCN_MAPPING_STATUS"].value = status

        except Exception as e:
            alert_warning(
                f"An error occurred while generating the mapping: {e}"
            )
            self.disabled = False
