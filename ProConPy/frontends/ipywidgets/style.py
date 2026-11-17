"""The style sheet of the ipywidgets adapter, written from the theme's tokens.

Each color is a JupyterLab theme variable with the token's light value as the fallback, e.g.,
var(--jp-brand-color1, #1976d2), so the GUI follows JupyterLab's light and dark themes. Every
rule is scoped by the class of one GUI, so two GUIs in one notebook do not affect each other.
This module and the adapter's layouts are the only places with widths and colors.
"""

from ..theme import CATEGORY_STRENGTHS, COLORS, FONT_SIZES, SPACING, WIDTHS
from .diagram import HEIGHT, TITLE_SIZE, VALUE_SIZE, WIDTH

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


def tint(value, percent):
    """Return the CSS of a color mixed with the background, percent of it the color."""
    return f"color-mix(in srgb, {value} {percent}%, {color('background')})"


def _categories(s):
    """Return the rules that show the categories of a diagram and of its options, by class:
    pcp-cat-<i> for the i-th category, in its strength of the one color of the categories
    (see theme.CATEGORY_STRENGTHS). A solid node has the text color of a selected option on
    it; a category without a fill has a light gray one, so that it does not look empty, and
    links with a dashed gray line. A node that still waits for its value is an outline,
    whatever its category. An option that is not available is gray, whatever its category, so
    a weak category's tint does not stand for it."""
    hue = color("category")
    rules = []
    for i, strength in enumerate(CATEGORY_STRENGTHS):
        c = f".pcp-cat-{i}"
        # The lines and texts of a weak category are still visible
        line = tint(hue, max(strength, 55))
        fill = tint(hue, strength) if strength else color('invalid_background')
        rules.append(f"""
{s} .pcp-node{c} rect {{ stroke: {hue}; fill: {fill}; }}
{s} .pcp-link{c} {{ stroke: {line if strength else color('muted')}; }}
{s} .pcp-arrow{c} path {{ fill: {line}; }}
{s} .pcp-segment{c} {{ color: {line if strength else color('muted')}; }}
{s} .pcp-choice{c} {{ border-left-color: {line if strength else color('border')}; }}
{s} .pcp-choice{c}:hover {{ background: {tint(hue, 8)}; }}
{s} .pcp-choice{c}.pcp-selected {{ background: {tint(hue, 20)}; border-color: {hue}; }}""")
        if strength >= 60:
            rules.append(f"""
{s} .pcp-node{c}:not(.pcp-node-unset) text,
{s} .pcp-node{c}:not(.pcp-node-unset) .pcp-node-title {{ fill: {color('on_selected')}; }}""")
    rules.append(f"""
{s} .pcp-diagram-svg .pcp-node.pcp-node-unset rect {{ fill: {color('surface')}; }}
{s} .pcp-choice.pcp-invalid {{ border-left-color: {color('border')}; }}""")
    return "".join(rules)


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
{s} .pcp-row {{ align-items: center; }}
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
{s} .pcp-group-names {{ flex-wrap: wrap; gap: {px('xs')}; margin-bottom: {px('m')}; }}
{s} .pcp-group-names .pcp-option {{ margin: 0; }}
{s} .pcp-diagram-view {{ flex-wrap: wrap; align-items: flex-start; gap: {px('l')}; }}
{s} .pcp-diagram-side {{ flex: 1 1 420px; min-width: 300px; max-width: 540px; }}
{s} .pcp-diagram-view > .pcp-group-panel {{ flex: 1 1 340px; min-width: 300px; }}
{s} .pcp-diagram {{ position: relative; width: 100%; aspect-ratio: {WIDTH} / {HEIGHT};
  display: block; overflow: visible; }}
{s} .pcp-diagram-drawing, {s} .pcp-diagram-drawing .widget-html-content {{ width: 100%;
  margin: 0; line-height: 0; }}
{s} .pcp-diagram-svg {{ width: 100%; height: auto; display: block; overflow: visible; }}
{s} .pcp-diagram .pcp-node-button {{ position: absolute; margin: 0; padding: 0;
  background: transparent; border: none; box-shadow: none; border-radius: 10px;
  cursor: pointer; }}
{s} .pcp-diagram .pcp-node-button:hover,
{s} .pcp-diagram .pcp-node-button:focus-visible {{ outline: 3px solid {color('active')};
  outline-offset: 2px; }}
{s} .pcp-hub {{ fill: {color('surface')}; stroke: {color('text')}; stroke-width: 2; }}
{s} .pcp-hub-title {{ font-weight: bold; font-size: 17px; fill: {color('text')};
  text-anchor: middle; }}
{s} .pcp-hub-detail {{ font-size: 11px; fill: {color('muted')}; text-anchor: middle; }}
{s} .pcp-node rect {{ stroke: {color('border')}; stroke-width: 2; fill: {color('surface')};
  transition: fill 0.3s, stroke 0.3s; }}
{s} .pcp-node-unset rect {{ stroke-dasharray: 5 4; }}
{s} .pcp-diagram-svg .pcp-node rect.pcp-node-ring {{ fill: none; stroke: {color('active')};
  stroke-width: 3; stroke-dasharray: none; }}
{s} .pcp-node-unset .pcp-node-ring {{ animation: pcp-pulse 0.9s ease-in-out infinite; }}
{s} .pcp-node text {{ text-anchor: middle; fill: {color('text')}; }}
{s} .pcp-node .pcp-node-title {{ font-size: {TITLE_SIZE}px; fill: {color('muted')}; }}
{s} .pcp-node-value {{ font-size: {VALUE_SIZE}px; font-weight: bold; }}
{s} .pcp-node-unset .pcp-node-value {{ font-weight: normal; font-style: italic;
  fill: {color('muted')}; }}
{s} .pcp-link {{ stroke-width: 2.5; fill: none; }}
{s} .pcp-link-unset {{ stroke: {color('border')}; stroke-dasharray: 2 4; stroke-width: 2; }}
{s} .pcp-link-none {{ stroke-dasharray: 6 5; }}
{s} .pcp-flow {{ stroke-dasharray: 7 5; animation: pcp-flow 2.4s linear infinite; }}
@keyframes pcp-flow {{ to {{ stroke-dashoffset: -24; }} }}
@keyframes pcp-pulse {{ 50% {{ stroke-opacity: 0.35; }} }}
@media (prefers-reduced-motion: reduce) {{
  {s} .pcp-flow, {s} .pcp-node-ring {{ animation: none; }} }}
{s} .pcp-caption .widget-html-content {{ display: flex; flex-wrap: wrap; align-items: baseline;
  gap: {px('m')}; margin-top: {px('s')}; }}
{s} .pcp-caption-label {{ color: {color('muted')}; }}
{s} .pcp-caption-text {{ font-family: var(--jp-code-font-family, monospace);
  font-weight: bold; overflow-wrap: anywhere; }}
{s} .pcp-segment-unset {{ color: {color('upcoming')}; font-weight: normal; }}
{s} .pcp-group-heading .widget-html-content {{ font-size: {FONT_SIZES['heading']}em;
  font-weight: bold; margin-bottom: {px('s')}; }}
{s} .pcp-choice-columns {{ gap: {px('m')}; }}
{s} .pcp-choice-column {{ gap: {px('s')}; min-width: 0; }}
{s} .pcp-choice-header .widget-html-content {{ text-transform: uppercase;
  letter-spacing: 0.06em; font-size: 0.85em; }}
{s} .pcp-choice {{ position: relative; border: 1px solid {color('border')};
  border-left: 5px solid {color('border')}; border-radius: {px('m')};
  padding: {px('s')} {px('m')}; background: {color('surface')}; min-width: 0;
  transition: background 0.2s; }}
{s} .pcp-choice-name {{ font-weight: bold; }}
{s} .pcp-choice-others {{ margin-bottom: {px('m')}; }}
{s} .pcp-choice-others .pcp-choice {{ border-color: {color('text')}; border-width: 2px;
  border-left-width: 5px; }}
{s} .pcp-choice-others .pcp-choice:hover {{ background: {tint(color('text'), 6)}; }}
{s} .pcp-choice-others .pcp-choice.pcp-selected {{ background: {tint(color('text'), 14)}; }}
{s} .pcp-choice-desc {{ color: {color('muted')}; font-size: 0.9em; line-height: 1.3; }}
{s} .pcp-choice.pcp-invalid {{ opacity: 0.55; }}
{s} .pcp-choice.pcp-invalid .pcp-choice-name {{ text-decoration: line-through; }}
{s} .pcp-choice.pcp-undecided .pcp-choice-name {{ font-style: italic; }}
{s} .pcp-cover {{ position: absolute; top: 0; left: 0; width: 100%; height: 100%; margin: 0;
  padding: 0; opacity: 0; cursor: pointer; }}
{s} .pcp-choice:has(.pcp-cover:focus-visible) {{ outline: 3px solid {color('active')};
  outline-offset: 2px; }}
{s} .pcp-presets-label {{ margin-top: {px('l')}; }}
{s} .pcp-presets {{ flex-wrap: wrap; gap: {px('s')}; }}
{s} .pcp-presets .pcp-preset {{ margin: 0; }}
{s} .pcp-preset {{ width: auto; border-radius: 14px; border: 1px solid {color('border')};
  background: {color('surface')}; }}
{s} .pcp-preset:hover {{ border-color: {color('active')}; color: {color('active')}; }}
{s} .pcp-check-line {{ margin: {px('xs')} 0; }}
{s} .pcp-check-line > .widget-inline-hbox, {s} .pcp-check-line > .widget-html {{
  height: auto; min-height: 0; margin-top: 0; margin-bottom: 0; }}
{s} .pcp-check-line .pcp-check {{ width: auto; }}
{s} .pcp-check-line .pcp-row {{ gap: {px('m')}; height: auto; }}
{s} .pcp-finalize {{ width: auto; height: auto; margin: 0; padding: 0 {px('m')};
  font-size: 0.9em; }}
{s} .pcp-check-line .pcp-check label {{ font-weight: bold; }}
{s} .pcp-check-desc {{ margin-left: 1.6em; font-size: 0.9em; }}
{s} .pcp-unavailable-row {{ flex-wrap: wrap; gap: {px('s')}; margin-top: {px('m')}; }}
{s} .pcp-unavailable-row .pcp-option {{ font-size: 0.85em; height: auto; }}
""" + _categories(s)
