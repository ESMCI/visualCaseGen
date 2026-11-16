"""The style sheet of the ipywidgets adapter, written from the theme's tokens.

Each color is a JupyterLab theme variable with the token's light value as the fallback, e.g.,
var(--jp-brand-color1, #1976d2), so the GUI follows JupyterLab's light and dark themes. Every
rule is scoped by the class of one GUI, so two GUIs in one notebook do not affect each other.
This module and the adapter's layouts are the only places with widths and colors.
"""

from ..theme import COLORS, FONT_SIZES, SPACING, WIDTHS

#: The shadow of a dialog, i.e., a question or an alert: JupyterLab's shadow variable, with a
#: value for a page that does not define it.
DIALOG_SHADOW = "var(--jp-elevation-z8, 0 4px 14px rgba(0, 0, 0, 0.22))"


def color(role):
    """Return the CSS of a color role: its JupyterLab variable with a fallback."""
    token = COLORS[role]
    return f"var({token.variable}, {token.light})"


def px(step):
    """Return a spacing step in CSS pixels."""
    return f"{SPACING[step]}px"


def em(width):
    """Return a width of WIDTHS, in em, as CSS."""
    return f"{WIDTHS[width]}em"


def css(scope):
    """Return the style sheet of a GUI whose root has the class scope."""
    s = f".{scope}"
    # ipywidgets gives HTML widgets the height of a one-line input; text that wraps needs
    # its own line height
    text = "line-height: 1.4; height: auto;"
    return f"""
{s} {{ max-width: {WIDTHS['gui_max_px']}px; width: 100%; color: {color('text')};
  background: {color('background')}; padding: {px('m')}; box-sizing: border-box; }}
{s} .widget-html-content {{ {text} }}
{s} .pcp-header {{ justify-content: space-between; align-items: center;
  border-bottom: 1px solid {color('border')}; padding-bottom: {px('s')};
  margin-bottom: {px('s')}; }}
{s} .pcp-title {{ font-size: {FONT_SIZES['title']}em; font-weight: bold; height: auto;
  margin-top: 0; margin-bottom: 0; }}
{s} .pcp-section .widget-html-content {{ font-weight: bold; margin-top: {px('m')}; }}
{s} .pcp-counts {{ width: auto; background: transparent; color: {color('warning')};
  border: 1px solid {color('warning')}; }}
{s} .pcp-counts-error {{ color: {color('error')}; border-color: {color('error')}; }}
{s} .pcp-scripts {{ display: none; }}
{s} .pcp-overview {{ flex-wrap: wrap; align-items: center; gap: {px('xs')};
  margin-bottom: {px('m')}; }}
{s} .pcp-step {{ width: auto; }}
{s} .pcp-step-closed {{ color: {color('closed')}; background: transparent; }}
{s} .pcp-step-active .widget-html-content {{ background: {color('active')};
  color: {color('on_selected')}; font-weight: bold; padding: 0 {px('m')};
  border-radius: {px('l')}; }}
{s} .pcp-step-upcoming {{ color: {color('upcoming')}; }}
{s} .pcp-step-separator {{ color: {color('upcoming')}; }}
{s} .pcp-group {{ border: 1px solid {color('border')}; border-left: 4px solid
  {color('border')}; border-radius: {px('s')}; padding: 0 {px('m')} {px('xs')};
  margin: {px('s')} 0; }}
{s} .pcp-group-title .widget-html-content {{ font-weight: bold; color: {color('text')};
  margin: {px('xs')} 0; }}
{s} .pcp-card {{ border: 1px solid {color('border')}; border-radius: {px('s')};
  margin: {px('s')} 0; }}
{s} .pcp-card-closed {{ background: {color('panel')}; }}
{s} .pcp-card-closed-header {{ align-items: center; padding: {px('xs')} {px('m')};
  min-height: calc(var(--jp-widgets-inline-height, 28px) + 2 * {px('xs')}); }}
{s} .pcp-card-title-closed .widget-html-content {{ font-weight: bold; color: {color('text')};
  white-space: nowrap; }}
{s} .pcp-card-current .pcp-card-title-closed .widget-html-content {{
  color: {color('active')}; }}
{s} .pcp-summary {{ flex: 1 1 auto; min-width: 0; margin: 0 {px('m')}; }}
{s} .pcp-summary .widget-html-content {{ color: {color('text')}; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; }}
{s} .pcp-bar {{ position: relative; cursor: pointer; }}
{s} .pcp-bar:hover {{ background: {color('border')}; }}
{s} .pcp-bar-button {{ position: absolute; top: 0; left: 0; width: 100%; height: 100%;
  margin: 0; padding: 0; opacity: 0; cursor: pointer; }}
{s} .pcp-card-active {{ border: 2px solid {color('active')}; }}
{s} .pcp-card-header {{ background: {color('active')}; justify-content: space-between;
  align-items: center; padding: {px('xs')} {px('m')}; }}
{s} .pcp-card-header-title .widget-html-content {{ color: {color('on_selected')};
  font-size: {FONT_SIZES['heading']}em; font-weight: bold; }}
{s} .pcp-card-header .jupyter-button {{ width: auto; }}
{s} .pcp-card-progress .widget-html-content {{ color: {color('on_selected')};
  margin-right: {px('m')}; white-space: nowrap; }}
{s} .pcp-card-body {{ padding: {px('m')}; }}
{s} .pcp-description .widget-html-content {{ font-size: var(--jp-content-font-size1, 1em);
  color: {color('text')}; margin-bottom: {px('s')}; }}
{s} .pcp-field {{ margin: {px('xs')} 0; }}
{s} .pcp-label {{ min-width: {em('label_em')}; }}
{s} .pcp-label .widget-html-content {{ font-weight: bold; }}
{s} .pcp-value .widget-html-content {{ color: {color('muted')}; }}
{s} .pcp-number input {{ width: {em('number_em')}; }}
{s} .pcp-text input {{ width: {em('text_em')}; }}
{s} .pcp-search input {{ width: {em('search_em')}; }}
{s} .pcp-list-tools {{ align-items: center; gap: {px('m')}; }}
{s} .pcp-list-title {{ border-bottom: 1px solid {color('panel')}; padding-bottom: {px('xs')};
  margin-bottom: {px('s')}; }}
{s} .pcp-option {{ width: auto; min-width: 0; max-width: 100%; }}
{s} .pcp-option.pcp-selected {{ background: {color('selected')};
  color: {color('on_selected')}; }}
{s} .pcp-option.pcp-invalid, {s} .pcp-check.pcp-invalid label {{ color: {color('invalid')};
  background: {color('invalid_background')}; text-decoration: line-through; }}
{s} .pcp-option.pcp-undecided {{ font-style: italic; }}
{s} .pcp-columns {{ gap: {px('s')}; }}
{s} .pcp-row {{ align-items: center; }}
{s} .pcp-column, {s} .pcp-column .widget-box {{ min-width: 0; overflow: hidden; }}
{s} .pcp-column .pcp-option {{ align-self: stretch; margin-left: 0; margin-right: 0; }}
{s} .pcp-column-title .widget-html-content {{ font-weight: bold; text-align: center; }}
{s} .pcp-table {{ grid-template-columns: minmax({em('option_em')}, max-content) 1fr;
  gap: 0 {px('m')}; align-items: center; }}
{s} .pcp-table .pcp-option {{ width: 100%; text-align: left; }}
{s} .pcp-desc .widget-html-content {{ color: {color('muted')}; }}
{s} .pcp-link {{ width: auto; background: transparent; color: {color('active')}; }}
{s} .pcp-message .widget-html-content {{ font-weight: bold; }}
{s} .pcp-error .widget-html-content {{ color: {color('error')}; }}
{s} .pcp-warning .widget-html-content {{ color: {color('warning')}; }}
{s} .pcp-info .widget-html-content {{ color: {color('muted')}; }}
{s} .pcp-success .widget-html-content {{ color: {color('success')}; }}
{s} .pcp-alert, {s} .pcp-prompt {{ max-width: {em('dialog_max_em')};
  background: {color('surface')}; border: 1px solid {color('border')};
  border-top: 3px solid {color('active')}; border-radius: {px('m')};
  box-shadow: {DIALOG_SHADOW}; padding: {px('m')} {px('l')}; }}
{s} .pcp-alert {{ align-self: flex-start; margin: {px('s')} 0; }}
{s} .pcp-prompt, {s} .pcp-alert-card {{ align-self: center; min-width: {em('dialog_min_em')};
  margin: {px('m')} auto {px('s')}; }}
{s} .pcp-alert-error, {s} .pcp-prompt-danger {{ border-top-color: {color('error')}; }}
{s} .pcp-alert-warning {{ border-top-color: {color('warning')}; }}
{s} .pcp-alert .pcp-message .widget-html-content {{ color: {color('text')};
  font-weight: normal; }}
{s} .pcp-implied, {s} .pcp-implied .widget-html-content {{ color: {color('muted')};
  font-style: italic; width: auto; }}
{s} .pcp-tool-title .widget-html-content {{ font-weight: bold; }}
{s} .pcp-log pre {{ max-height: 28em; overflow: auto; background: {color('panel')};
  padding: {px('s')}; }}
{s} .pcp-copy {{ width: 100%; height: 12em; }}
{s} .pcp-tool {{ border: 1px solid {color('border')}; border-radius: {px('s')};
  padding: {px('s')} {px('m')}; margin: {px('s')} 0 0; }}
{s} .pcp-prompt-buttons {{ justify-content: center; gap: {px('m')}; }}
{s} .pcp-prompt-buttons .jupyter-button {{ width: auto; min-width: 6em; }}
{s} .pcp-button-danger {{ background: {color('error')}; color: {color('on_selected')}; }}
{s} .pcp-button-safe {{ background: {color('success')}; color: {color('on_selected')}; }}
{s} .pcp-matrix {{ gap: {px('xs')}; }}
{s} .pcp-matrix input {{ width: 100%; }}
"""
