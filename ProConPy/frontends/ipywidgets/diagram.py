"""The drawing of a Diagram (see ProConPy.frontends.screen) as SVG: the hub in the middle and
the nodes around it, each where its place says (Node.place), or else evenly on a ring, the
first at the top and the others clockwise. A place is in shares of the reach (REACH), so any
place from -1 to 1 keeps the node in the drawing. A node's category is one of the categories,
or "".

A node is a rounded box with two lines: its title, and its value in bold; a node without a
value has its title alone, or "choose" below it if the panel next to the diagram shows its
group. Its line to the hub shows its category's link: two lanes with arrows both ways
("both"), one lane with an arrow into the hub ("in"), or a dashed line without arrows ("none");
a node without a category has a dotted line. The lanes with arrows move, as data flowing along
them, unless the browser asks for reduced motion. The node that the panel next to the diagram
shows has a ring.

The colors come from the style sheet, by class: pcp-cat-<i> for the i-th category (see
Presentation.categories), so the drawing holds no color. The adapter lays a transparent
button over each node, at the node's box (see node_boxes), in percent of the drawing's size.
"""

import html
import math
import re

#: The size of the drawing, in its own units.
WIDTH, HEIGHT = 520, 304
#: The center of the hub, and the farthest a node's center can be from it, to the side and up
#: or down, in the drawing's units: a node there still fits in the drawing.
CENTER = (WIDTH / 2, 156)
REACH = (189, 122)
#: The radii of the hub, and the size of a node.
HUB = (52, 34)
NODE = (138, 48)
#: The sizes of the fonts of a node's title and value, which the style sheet sets too.
TITLE_SIZE, VALUE_SIZE = 11.5, 15.5
#: The space between a line's end and the hub or a node, and between the two lanes of a
#: two-way link.
GAP, LANE = 5, 4


def node_centers(nodes):
    """Return the centers of nodes in the drawing: each at its place, or else evenly on a
    ring, the first at the top and the others clockwise. Raise ValueError for a place outside
    the reach."""
    cx, cy = CENTER
    centers = []
    for i, node in enumerate(nodes):
        if node.place:
            x, y = node.place
            if not (-1 <= x <= 1 and -1 <= y <= 1):
                raise ValueError(f"The place {node.place} of node {node.group!r} is not "
                                 f"within -1 and 1.")
        else:
            angle = math.radians(90 - 360 * i / len(nodes))
            x, y = math.cos(angle), math.sin(angle)
        centers.append((cx + x * REACH[0], cy - y * REACH[1]))
    return centers


def node_boxes(nodes):
    """Return the box of each node as (left, top, width, height), in percent of the drawing's
    width and height."""
    w, h = NODE
    return [(100 * (x - w / 2) / WIDTH, 100 * (y - h / 2) / HEIGHT, 100 * w / WIDTH,
             100 * h / HEIGHT) for x, y in node_centers(nodes)]


def _ends(x, y):
    """Return the two ends of the line from the hub to a node centered at (x, y): on the
    hub's ellipse and on the node's box, each GAP away."""
    cx, cy = CENTER
    dx, dy = x - cx, y - cy
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    hub = 1 / math.hypot(ux / HUB[0], uy / HUB[1]) + GAP
    w, h = NODE[0] / 2, NODE[1] / 2
    node = min(w / abs(ux) if ux else math.inf, h / abs(uy) if uy else math.inf) + GAP
    return (cx + ux * hub, cy + uy * hub), (x - ux * node, y - uy * node), (-uy, ux)


def _line(a, b, classes, marker=None):
    marker = f' marker-end="url(#{marker})"' if marker else ""
    return (f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}" '
            f'class="{classes}"{marker}/>')


def _shift(point, normal, by):
    return point[0] + normal[0] * by, point[1] + normal[1] * by


def _link(node, center, index, link, uid):
    """Return the SVG of a node's link to the hub."""
    hub, end, normal = _ends(*center)
    if not node.category:
        return _line(hub, end, "pcp-link pcp-link-unset")
    cat = f"pcp-cat-{index}"
    marker = f"{uid}-arrow-{index}"
    if link == "both":
        return (_line(_shift(hub, normal, LANE), _shift(end, normal, LANE),
                      f"pcp-link pcp-flow {cat}", marker)
                + _line(_shift(end, normal, -LANE), _shift(hub, normal, -LANE),
                        f"pcp-link pcp-flow {cat}", marker))
    if link == "in":
        return _line(end, hub, f"pcp-link pcp-flow {cat}", marker)
    return _line(hub, end, f"pcp-link pcp-link-none {cat}")


#: The width of a character, about, as a share of the font's size.
CHARACTER = 0.62


def _text(x, y, text, classes, width=None, size=None):
    """Return an SVG text centered at x, squeezed to width if it would be wider in a font of
    size."""
    fit = (f' textLength="{width}" lengthAdjust="spacingAndGlyphs"'
           if width is not None and len(text) * size * CHARACTER > width else "")
    return (f'<text x="{x:.1f}" y="{y:.1f}" class="{classes}"{fit}>'
            f'{html.escape(text)}</text>')


def svg(diagram, categories, focus, uid):
    """Return the SVG of a diagram whose nodes have categories of categories, with a ring
    around the node of the group focus. uid makes the ids of the arrows unique in the page;
    its characters other than letters, digits, "_" and "-", e.g., the space of a stage's name,
    become "_", since they would break the ids or the references to them."""
    uid = re.sub(r"[^A-Za-z0-9_-]", "_", uid)
    index = {c.name: i for i, c in enumerate(categories)}
    links = {c.name: c.link for c in categories}
    unknown = {n.category for n in diagram.nodes} - set(index) - {""}
    if unknown:
        raise ValueError(f"The categories {sorted(unknown)} of nodes are not among the "
                         f"categories.")
    centers = node_centers(diagram.nodes)
    parts = [f'<svg viewBox="0 0 {WIDTH} {HEIGHT}" class="pcp-diagram-svg" '
             f'role="img" aria-label="{html.escape(diagram.hub)}">', "<defs>"]
    for i in range(len(categories)):
        parts.append(f'<marker id="{uid}-arrow-{i}" class="pcp-arrow pcp-cat-{i}" '
                     f'viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" '
                     f'markerHeight="5" orient="auto"><path d="M0,0 L10,5 L0,10 z"/></marker>')
    parts.append("</defs>")
    for node, center in zip(diagram.nodes, centers):
        parts.append(_link(node, center, index.get(node.category),
                           links.get(node.category), uid))
    cx, cy = CENTER
    parts.append(f'<ellipse cx="{cx}" cy="{cy}" rx="{HUB[0]}" ry="{HUB[1]}" class="pcp-hub"/>')
    parts.append(_text(cx, cy + (1 if diagram.hub_detail else 6), diagram.hub, "pcp-hub-title"))
    if diagram.hub_detail:
        parts.append(_text(cx, cy + 15, diagram.hub_detail, "pcp-hub-detail"))
    w, h = NODE
    for node, (x, y) in zip(diagram.nodes, centers):
        classes = ["pcp-node"]
        if node.category in index:
            classes.append(f"pcp-cat-{index[node.category]}")
        if not node.value:
            classes.append("pcp-node-unset")
        if node.group == focus:
            classes.append("pcp-node-focus")
        parts.append(f'<g class="{" ".join(classes)}">')
        if node.group == focus:
            parts.append(f'<rect x="{x - w / 2 - 6:.1f}" y="{y - h / 2 - 6:.1f}" '
                         f'width="{w + 12}" height="{h + 12}" rx="15" class="pcp-node-ring"/>')
        parts.append(f'<rect x="{x - w / 2:.1f}" y="{y - h / 2:.1f}" width="{w}" '
                     f'height="{h}" rx="10"/>')
        value = node.value or ("choose" if node.group == focus else "")
        parts.append(_text(x, y - 5 if value else y + 4, node.title, "pcp-node-title", w - 12,
                           TITLE_SIZE))
        if value:
            parts.append(_text(x, y + 14, value, "pcp-node-value", w - 12, VALUE_SIZE))
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)
