import logging
from IPython.display import display, Javascript
from ipywidgets import VBox, Button, Output

from ProConPy.out_handler import handler as owh
from ProConPy.dialog import alert_warning
from ProConPy.config_var import cvars
from ProConPy.stage import Stage
from visualCaseGen import custom_grid_layout as layout
from visualCaseGen.custom_widget_types.cvars_config import CvarsConfig
from visualCaseGen.tools import mom6_forge

logger = logging.getLogger("\t" + __name__.split(".")[-1])


class MOM6ForgeLauncher(VBox):
    """A widget to create and launch a new mom6_forge notebook. The widget is enabled when all the
    required parameters for mom6_forge are set."""

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        cvars['MB_ATTEMPT_ID'].value = None
        self.required_mom6_forge_vars = [cvars[name] for name in mom6_forge.INPUTS]

        # observe changes in the required variables
        for var in self.required_mom6_forge_vars:
            var._widget.observe(self._on_required_var_change, names="_property_lock", type="change")

        # Create the main child widgets: Launcg button, Output, and Confirm button

        self._btn_launch_mom6_forge = Button(
            description="Launch mom6_forge",
            button_style="success",
            layout={"width": "160px", "margin": "10px", "align_self": "center"},
        )
        self._btn_launch_mom6_forge.on_click(self._on_btn_launch_clicked)

        self._out = Output()

        self._btn_confirm_completion = Button(
            description="Confirm completion",
            layout={
                "width": "max-content",
                "margin": "10px",
                "align_self": "center",
                "display": "none",
            },
        )
        self._btn_confirm_completion.on_click(self._on_btn_confirm_completion_clicked)

        self.children = [
            self._btn_launch_mom6_forge,
            self._out,
            self._btn_confirm_completion,
        ]

    @property
    def disabled(self):
        return super().disabled

    @disabled.setter
    def disabled(self, value):
        self._out.clear_output()
        self._btn_launch_mom6_forge.disabled = value
        self._btn_confirm_completion.disabled = value

    @staticmethod
    def get_custom_ocn_grid_path():
        """Return the path to the directory where the custom ocean grid files are to be stored."""
        return layout.ocn_dir(cvars["CUSTOM_GRID_PATH"].value)

    def _on_required_var_change(self, change):
        """If any of the required variables are changed, reset the attempt id and mom6_forge_status."""
        self._btn_confirm_completion.layout.display = "none"
        cvars['MB_ATTEMPT_ID'].value = None
        cvars["MOM6_BATHY_STATUS"].value = None
        self._out.clear_output()

    @owh.out.capture()
    def _on_btn_launch_clicked(self, b):
        """Function to launch the mom6_forge notebook. The function first checks if all the required
        parameters are set. If not, it displays a warning message. If all required parameters are set,
        it generates a new mom6_forge notebook and opens it in a new tab. The user is then prompted to
        execute the notebook and confirm completion. Once the notebook is executed, the user can click
        the "Confirm completion" button to proceed to the next stage."""

        if any(var.value is None for var in self.required_mom6_forge_vars):
            remaining_params = [
                var.name for var in self.required_mom6_forge_vars if var.value is None
            ]
            alert_warning(
                f"Please specify all the required parameters before launching mom6_forge: {remaining_params}"
            )
            return

        # Reset the attempt_id and mom6_forge_status
        new_attempt_id = mom6_forge.new_attempt_id()
        cvars['MB_ATTEMPT_ID'].value = new_attempt_id
        cvars["MOM6_BATHY_STATUS"].value = None

        # Determine the path to the new notebook
        custom_ocn_grid_name = cvars["CUSTOM_OCN_GRID_NAME"].value
        nb_path = layout.notebook_file(custom_ocn_grid_name, new_attempt_id)

        # Launch the mom6_forge notebook
        self._launch_mom6_forge(nb_path)

        # Display a message to the user in the output widget
        with self._out:
            self._out.clear_output()
            print(
                'Note: Clicking the "Launch mom6_forge" button generates a new notebook that '
                "should open in a new tab automatically. If not, try manually opening the notebook "
                f"at the following location: {nb_path}. Follow the instructions and run all cells "
                'in the notebook. Once done, click the "Confirm completion" button to proceed.'
            )

        # Display the confirm completion button
        self._btn_confirm_completion.layout.display = ""

    @owh.out.capture()
    def _on_btn_confirm_completion_clicked(self, b):
        """Function to confirm completion of mom6_forge. The function checks if all the required
        files are created. If so, it confirms completion of mom6_forge. If not, it displays a
        warning message."""

        custom_ocn_grid_path = MOM6ForgeLauncher.get_custom_ocn_grid_path()
        if custom_ocn_grid_path is None:
            alert_warning(
                "No custom_ocn_grid_path found. Cannot confirm completion of mom6_forge"
            )
            return

        attempt_id = cvars['MB_ATTEMPT_ID'].value
        if attempt_id is None:
            alert_warning(
                "No attempt_id found. Cannot confirm completion of mom6_forge"
            )
            return

        # required files:
        custom_ocn_grid_name = cvars["CUSTOM_OCN_GRID_NAME"].value

        warning_msg = (
            "Cannot confirm completion of mom6_forge. Make sure you've executed all "
            + "of the cells in the mom6_forge notebook. The following file is missing: "
        )

        # See if all required files are created:
        for file in mom6_forge.required_files(CvarsConfig()):
            if not file.exists():
                alert_warning(warning_msg + f"{file}")
                return

        # If all files are found, confirm completion
        logger.info(f"Confirmed completion of mom6_forge for {custom_ocn_grid_name}")
        cvars["MOM6_BATHY_STATUS"].value = None
        cvars["MOM6_BATHY_STATUS"].value = "Complete"

        # Proceed to the next stage
        Stage.proceed()

    def _launch_mom6_forge(self, nb_filepath):
        """Generate a new mom6_forge notebook and open it in a new tab. This method gets called when
        the user clicks the "Launch mom6_forge" button."""
        mom6_forge.write_notebook(mom6_forge.notebook(CvarsConfig()), nb_filepath)
        MOM6ForgeLauncher._open_notebook_in_browser(nb_filepath)

    def _open_notebook_in_browser(nb_filepath):
        """Open the new mom6_forge notebook in the browser. This function is called after the notebook
        is generated. It opens the notebook in a new tab in the browser."""

        # Open the new notebook in the browser
        js = f"""
            var curr_url = window.location.href.split('/')
            var new_url = curr_url[0] + '//'
            let update_url = true
            for (var i = 1; i < curr_url.length; i++) {{
                console.log(curr_url[i], new_url)
                if (!curr_url[i].endsWith("ipynb")) {{
                    new_url += curr_url[i] + '/'
                }}
                if (curr_url[i] === "tree") {{
                    update_url = false
                }}
            }}
        
            if (update_url === true) {{
                new_url += "tree/"
            }}
        
            new_url += "{nb_filepath}"
            window.open(new_url)
        """
        display(Javascript(js))
