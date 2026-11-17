"""The parts of a Diagram (see ProConPy.frontends.screen) as HTML: the hub as a box at the top,
and below it a vertical trunk with one row per node, in the order of the nodes. The adapter
makes each row a box with a transparent button over it, as it does for an option's card.

A row has a short link from the trunk on its left, which shows its category's link: one line
with arrows both ways ("both"), one arrow into the trunk ("in"), or a dashed line ("none"); a
node without a category has a dotted line. The row shows the node's title, and its value on
the right, or "choose" if the panel next to the diagram shows its group. The drawing does not
move.

The colors and the sizes come from the style sheet: the colors by class, pcp-cat-<i> for the
i-th category (see Presentation.categories), and the link's size by class pcp-edge-svg, so the
HTML holds no color and no size in pixels.
"""

import html

#: The size of a link in its own units, which the style sheet scales: from the trunk to the
#: row, and its height.
LINK = (26, 30)
#: The length and the half width of an arrow's head, in the link's units.
HEAD = (7, 3.5)


def hub(diagram):
    """Return the HTML of a diagram's hub: its name in bold and its detail."""
    detail = f" {html.escape(diagram.hub_detail)}" if diagram.hub_detail else ""
    return f"<b>{html.escape(diagram.hub)}</b>{detail}"


def _head(x, y, direction, classes):
    """Return an arrow's head with its tip at (x, y), pointing right if direction is 1 or
    left if -1."""
    back = x - direction * HEAD[0]
    return (f'<path d="M{x},{y} L{back},{y - HEAD[1]} L{back},{y + HEAD[1]} z" '
            f'class="pcp-edge-head {classes}"/>')


def link(cat, kind):
    """Return the SVG of a row's link from the trunk, for the category whose class is cat
    ("" for a node without a category) and whose link is kind (see Category.link)."""
    width, height = LINK
    y = height / 2
    if not cat:
        classes, start, end, heads = "pcp-edge-unset", 0, width, ""
    else:
        if kind == "both":
            classes, start, end = cat, HEAD[0], width - HEAD[0]
            heads = _head(0, y, -1, cat) + _head(width, y, 1, cat)
        elif kind == "in":
            classes, start, end = cat, HEAD[0], width
            heads = _head(0, y, -1, cat)
        else:
            classes, start, end, heads = f"pcp-edge-none {cat}", 0, width, ""
    return (f'<svg viewBox="0 0 {width} {height}" class="pcp-edge-svg" aria-hidden="true">'
            f'<line x1="{start}" y1="{y}" x2="{end}" y2="{y}" class="pcp-edge {classes}"/>'
            f'{heads}</svg>')


def node(node, shown):
    """Return the HTML of a node's row: its title, and its value, or "choose" if shown, i.e.,
    if the panel next to the diagram shows its group."""
    value = (f'<span class="pcp-node-value">{html.escape(node.value)}</span>' if node.value
             else '<span class="pcp-node-choose">choose</span>' if shown else "")
    return f'<span class="pcp-node-title">{html.escape(node.title)}</span>{value}'
