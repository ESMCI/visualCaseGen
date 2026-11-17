# The GUI on the kernel engine: design

`GUI(engine="kernel")` starts this GUI; `GUI()` stays the GUI of the ConfigVar engine. The
module docstrings hold the details, e.g., the adapter's drawing and the random walks; this note
gives the parts and how they fit.

## Modules
`ProConPy/frontends/` knows nothing about CESM, and only `ipywidgets/` imports a toolkit:
 - `screen.py`: the `Screen` and its parts, as frozen dataclasses; `Presentation`, the hooks an
   application fills; the field kinds; the search rule.
 - `controller.py`: `Intent`, `Outcome` and `Controller`, which takes an intent, calls the
   views and returns the next `Screen`. It is the one place that catches exceptions.
 - `tools.py`: `Tool`, `ToolResult`, `run_subprocess`, `run_function` (a function in a new
   Python process) and `ToolRun` (a thread).
 - `startup.py`: named startup phases, timed and run in order; `log.py`: the log of one GUI.
 - `theme.py`: the design tokens; `text.py`: the text adapter.
 - `ipywidgets/adapter.py` and `ipywidgets/style.py`: the Jupyter adapter and its CSS;
   `ipywidgets/diagram.py`: the parts of a diagram as HTML.

visualCaseGen, the kernel GUI only: `presentation.py` (the table of fields, the summaries and
the suggestions), `configuration.py` (`SessionConfig`, the mapping of decision 1), and
`kernel_gui.py` (`KernelGUI`, its startup phases, and `kernel_controller` for a session of
one's own). `pipeline.py` gains `HEADINGS`. Shared by both GUIs: `custom_grid_layout.py`,
`tools/` (mom6_forge, the CLM modifiers, the runoff map, the WW3 inputs, the case creator) and
`case_plan.py`. The ConfigVar widgets call them with `CvarsConfig()`
(`custom_widget_types/cvars_config.py`).

## Screen and intents
```python
Screen(phase, title, startup, overview, cards, status_line, log, log_level, view, help, open)
StartupPanel(phases=(Phase(name, seconds, state), ...), failed, message, details)
OverviewEntry(stage, title, state, heading, summary)     # closed, active or upcoming
StageCard(stage, title, description, headings, state, summary, buttons, fields, tool,
          message, prompt, just_closed, progress, focus,  # focus: open; else folded
          group, diagram, categories, presets)            # group: the one shown
Field(name, kind, label, hint, group, others_label, text, editable, message,   # all fields
      options, search, total, unavailable, show_unavailable,      # lists
      apply,                                                      # checkbox lists
      path, folder, pattern, rows, columns, cells,                # paths, matrices
      implied, suggested)                                         # hints
Apply(ticked, changes, allowed, reason, last) # what Apply would do to a checkbox list
OptionRow(text, description, valid, selected, ticked, reason, category)
Diagram(hub, nodes=(Node(group, title, value, category, hint, prompt, place), ...),
        hub_detail, caption_label, caption=(Segment(text, category, unset), ...))
Category(name, label, description, link)      # Presentation.categories(), in order
Preset(name, label, description, values)
ToolPanel(title, actions, fields, state, log, result, result_ok, details, links, can_cancel)
Button(name, label, enabled, hint, role)      # role: danger, safe or ""
Prompt(text, buttons, stage, level)           # level: danger or info
Message(level, text, details)
```
Intents (`Intent.<kind>(...)`): `start`, `set`, `pick`, `toggle`, `apply`, `search`, `page`,
`unavailable`, `explain`, `button` (apply_defaults, revert, reopen, back, confirm, continue,
change_confirmed, cancel, start_over), `preset`, `show_group`, `run_tool`, `cancel_tool`,
`show` and `log_level`. A cell of a matrix field is set by its name, e.g.,
`set FSURDAT_MATRIX/<row>/3` (`screen.cell_name`). `handle(intent)` returns the next screen and
an `Outcome`: accepted, refused, undecided, error, or none.

## Groups and the compset diagram
A card whose fields all have groups shows one group at a time (`StageCard.group`): the group
the user chose (`show_group`) while its values stay, or else the next group that needs a value.
The card's diagram (`Presentation.diagram`) chooses the group by its nodes, and the controller
refuses one that leaves out a group of the fields; without a diagram, a row of the groups'
names does. Options with categories (`Presentation.categories`) are cards
in one column per category. The ipywidgets adapter shows the diagram as the hub above a
trunk with a row per node, in a panel next to the fields' panel; the row of the shown group
is joined to the fields' panel, as a tab is (see `ipywidgets/diagram.py`). visualCaseGen gives
Models to Include and the three stages of a custom compset a diagram of CESM's coupler, with
the component classes in the order of the compset long name, which builds up below it. Its
categories are the kinds of models: active, data and stub.

## Field kinds
 - buttons: the modes, OCN_GRID_EXTENT, OCN_CYCLIC_X, OCN_IC_MODE, the Booleans of fsurdat;
   COMP_<c>_FILTER, COMP_<c> and COMP_<c>_PHYS, without what `presentation.hidden` leaves
   out, e.g., the dead test models and the physics of the other models.
 - option table: COMPSET_ALIAS, GRID and the component grids.
 - checkbox list: COMP_<c>_OPTION. Ticks make a draft, which "Finalize selection (N)" sends,
   a button on the line of the option ticked last.
 - dropdown: INITTIME and MACHINE, with the valid options only.
 - number: OCN_NX, OCN_NY, OCN_LENX, OCN_LENY, T_REF and the numbers of fsurdat.
 - text: the names, e.g., CUSTOM_OCN_GRID_NAME, and FSURDAT_AREA_SPEC.
 - path: CUSTOM_GRID_PATH and CASEROOT (new folders), and the input files (existing *.nc): a
   file explorer, open until a path is chosen; without ipyfilechooser, a text field.
 - matrix: the fsurdat modifier's monthly values, a field of its tool.

A long list hides its unavailable options until "Show N unavailable"; a short one mutes them. A
text box sends its value when it loses the focus, so a stage with a text or number field ends
with a Continue, something to click after typing. A variable without a row in
`presentation.FIELDS` gets its kind from its declaration.

The field's `implied` is the session's implied value (`View.implied`), asked of a field with
one valid option, e.g., a set, where the empty set may be valid too, and of a number. The
frontend never works an implied value out itself. A field without one may show the
presentation's suggestion (`Presentation.suggestions`, `Field.suggested`) as a button
"Use <value>"; nothing is filled in. visualCaseGen suggests the land mesh, the surface
data and the area to modify, with the functions of `tools/clm_modifiers.py`.

## What asks for attention
A question the user answers (a prompt: Confirm, Continue, Change or Cancel, Start over, Apply)
is framed as a dialog in its card, and so is an error or a warning. One of them asks at a time,
by urgency (`Controller._attention`).

## Tools
`tools.py` describes a tool and its run. The controller's configuration puts the values a tool
makes for later tools (`Tool.provides()`, e.g., mom6_forge's `MB_ATTEMPT_ID`) in front of
`SessionConfig`. `ToolRun` posts its news to the GUI's event loop with `call_soon_threadsafe`;
without a loop, `wait_for_tool` waits. A run of a stage that stops being active is cancelled,
and while a tool runs, its fields cannot be set.

A stage that waits for a confirmation asks for it below the panel, with what is left from
`tool.confirmable(config)`: by default, a successful last run whose inputs and own fields are
those of now, so a changed input or matrix cell asks for a new run. Confirm is always enabled,
since the mom6_forge notebook writes its files outside the GUI, and a click checks again. A
tool's action is enabled while an input is missing, since the value typed last arrives just
before the click; a click with an input still missing names it. A successful Create Case
confirms Launch at once (`confirms=("create",)`). Start over reverts the first stage and resets
the tools (`Tool.reset`), and a reopened launch stage drops the run that confirmed it. The map
generator and the WW3 writer run in a new Python process (`run_function`).

## The case creator's plan
`case_plan.py` describes the plan. A custom grid's `<model_grid>` has `<grid name="glc">` from
CUSTOM_GLC_GRID unless it is null, and the xmlchange path sets GLC_GRID.
`tests/1_unit/test_case_plan.py` compares the printed plans of seven configurations with
recorded texts.

## Errors and logs
 - An intent: the controller catches. The message goes to the stage card with the traceback as
   its details, and to the log; the next intent works.
 - A startup phase: `Startup` catches. The panel shows the phase, the message, the details and
   "Try again".
 - A tool: `ToolRun` catches, and the case creator keeps the traceback of its own failures.
   The panel shows the result, the details and the output.
`Log` (see `log.py`) keeps the records of `ProConPy`, `visualCaseGen` and the CIME interface
(logger `"  cime_interface"`) at its level, and those of CIME at CIME's own level. The
header's one button reads "Help", or the warnings and errors since the log was read; it opens
the help with the log. The widgets do not show the status line, since the cards show each
outcome; the text adapter prints it.

## Screens
Every reached stage is a bordered card in pipeline order. One card is open; the others fold to
their header bar. The stages of a branch of a Choice are a framed group under its heading
(`HEADINGS`, which a test keeps equal to the branches' first stages).
A click on a folded bar returns to its stage, and "▲ Back" to the finished stage before the
current one. If no later stage has a choice, the stage reopens at once. Otherwise its card
opens with its values, the session stays as it is, and a change there is first checked as if
the stage were reopened (`View.check(value, reopened=True)`); a valid change waits for "Change"
or "Cancel" in a question that names the later stages it clears.

When an action closes stages with implied values, the screen stays on the first such stage,
with "Your choices imply the remaining values of ..." and a Continue; the session has already
moved on. An action that closes its stage by choosing several values at once, such as a preset
("Fully coupled" in Components) or Apply defaults, keeps that stage's card open in the same
way, with "Check the values, then continue." Once all stages are closed, the last card offers
"Start over" and says that returning to an earlier stage makes a new version of the case.

## The ipywidgets adapter
The adapter builds again only the parts of a screen that changed and reuses their widgets by
name, so a stage change reaches the browser in one message (see the module's docstring). The GUI
runs no JavaScript, with two exceptions, in a hidden Output: one script opens a document a tool
names (`Screen.open`) in a new tab, and one scrolls the notebook to the card with the focus.
Each does only what the GUI can do without: a notebook that runs no scripts shows the
document's link and does not scroll.

## For the other frontends
 - Textual: an adapter that renders the same `Screen` and sends the same intents; `text.py` is
   its seed. Startup runs in a Textual worker, and the tools' news goes through
   `App.call_from_thread`.
 - A web page: Voila on Binder serves the ipywidgets GUI as it is. A browser adapter would send
   intents and receive screens as JSON (`dataclasses.asdict`; frozensets as lists).
 - A saved catalog: the startup phases "CIME interface" and "catalog" are the seam, replaced by
   reading a saved `Catalog`. Its `cime` must then carry what the GUI reads from CIME's
   interface, beyond what Show Commands reads: the descriptions of the options
   (`derived.tooltips`), the output folder (`CesmPresentation.output_root`), the CLM
   suggestions, and for a custom grid the ccs_config files, the meshes and the maps.
   `GUI(engine="kernel", tools=False)` leaves out the tools; a demo without custom grids needs
   none of the last.
 - A batch run: the lines of the text adapter are already a script (see the demo notebook and
   `tests/2_integration/test_kernel_gui.py`).
