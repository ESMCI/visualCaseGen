"""The design tokens of the frontends, i.e., the named colors, spacing steps, font sizes and
widths that every adapter renders in its own way.

A color has a role, e.g., "active" for the stage the user is on, and three renderings: the
JupyterLab theme variable that a notebook adapter uses, so the GUI follows the light and dark
themes, and a light and a dark value for frontends without such variables, e.g., a terminal.
Some roles have the same values, e.g., "active" and "selected"; each is a role of its own, so
that one can change without the other. The spacing steps are in pixels, the font sizes
relative to the body's, and the widths in the unit their names say.
"""

from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class Color:
    """A color: its JupyterLab variable, and its light and dark values."""

    variable: str
    light: str
    dark: str


#: The colors, by role.
COLORS = MappingProxyType({
    "text": Color("--jp-ui-font-color1", "#212121", "#e0e0e0"),
    "muted": Color("--jp-ui-font-color2", "#616161", "#9e9e9e"),
    "closed": Color("--jp-ui-font-color2", "#616161", "#9e9e9e"),
    "active": Color("--jp-brand-color1", "#1976d2", "#64b5f6"),
    "upcoming": Color("--jp-ui-font-color3", "#9e9e9e", "#757575"),
    "invalid": Color("--jp-ui-font-color3", "#9e9e9e", "#757575"),
    "invalid_background": Color("--jp-layout-color2", "#eeeeee", "#212121"),
    "selected": Color("--jp-brand-color1", "#1976d2", "#64b5f6"),
    "on_selected": Color("--jp-ui-inverse-font-color1", "#ffffff", "#000000"),
    "error": Color("--jp-error-color1", "#d32f2f", "#ef5350"),
    "warning": Color("--jp-warn-color1", "#f57c00", "#ffa726"),
    "success": Color("--jp-success-color1", "#388e3c", "#66bb6a"),
    "border": Color("--jp-border-color1", "#bdbdbd", "#616161"),
    "background": Color("--jp-layout-color1", "#ffffff", "#111111"),
    "surface": Color("--jp-layout-color0", "#ffffff", "#000000"),
    "panel": Color("--jp-border-color2", "#e0e0e0", "#424242"),
    "category": Color("--jp-info-color1", "#0097a7", "#4dd0e1"),
})

#: The strength of the color "category" for each category of options (see screen.Category),
#: e.g., kinds of models, in the order of a diagram's categories, in percent.
CATEGORY_STRENGTHS = (100, 22, 0)

#: The spacing steps, in pixels.
SPACING = MappingProxyType({"xs": 2, "s": 4, "m": 8, "l": 16})

#: The font sizes, relative to the body's.
FONT_SIZES = MappingProxyType({"heading": 1.1, "title": 1.3})

#: The widths: the GUI's maximum in pixels; the label, number, text and search fields and the
#: options of a table in characters (em); and the least and the most width of a dialog, i.e.,
#: a question the user answers, which a frontend shows narrower than the card it asks in.
WIDTHS = MappingProxyType({"gui_max_px": 1100, "label_em": 16, "number_em": 9,
                           "text_em": 24, "search_em": 24, "option_em": 14,
                           "dialog_min_em": 20, "dialog_max_em": 40})

#: The marks of the states of a stage, for frontends that show text.
MARKS = MappingProxyType({"closed": "✓", "active": "●", "upcoming": "○"})
