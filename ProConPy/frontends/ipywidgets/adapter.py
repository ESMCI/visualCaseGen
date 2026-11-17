"""The ipywidgets adapter: it shows a Screen as widgets in a notebook, and sends the user's
actions to the controller as intents.

The screen is drawn under a header with the title and one button, on one line: Help, or the
number of warnings and errors since the log was read; either opens the help, which shows the
log. The status line is not shown, since the cards show the outcome of each intent. The stages
are a list of stage cards under a line of steps. One card is open, with a colored header: the
current stage's, which says so and counts the values set, or a finished stage's that the user
returned to. The other cards are folded, i.e., a header bar alone, with their values; a click
anywhere on the bar returns to the stage, through a transparent button that covers the bar. A
branch of a Choice is a framed group of cards under its heading. A question in a card looks like
a dialog that came up: narrower than the card, centered, raised by a shadow, with a top edge in
red if an answer clears choices, else in blue; a button that clears choices is red, and one that
keeps them is green. An error or a warning, e.g., why an option cannot be chosen, looks the
same, below its field or centered in the card; the controller shows one of them or a question at
a time. A tool's panel is a plain section, below the tool's own fields.

Each part of a screen, e.g., a stage card or a field, gets its widgets from that part alone.
After each intent, the adapter takes the next screen and builds again only the parts that
changed; an unchanged part keeps its widgets. A part that is built again reuses the widgets of
its last build that have a name, e.g., the button of an option or the box of a card, and sets
their traits to the new values; a widget without a name is new each time. So a click that
changes the validity of a few options changes a few classes in the browser, and the browser
keeps the other widgets as they are.

The browser handles each message on its own, and may show the screen between two messages.
So a change of the list of cards comes in one message. A card is a part by its stage and its
form, i.e., folded or open, finished or current, so a card that folds or opens is a new part,
built from new widgets; a group of cards is named by its cards' forms, so a group whose cards
change is a new box. The list of cards, which holds them, then changes once. Until that
message, the browser shows the old cards as they were. The widgets that a build no longer uses
are closed at the next render, and their events are ignored until then, since the browser may
still send one (see _drop).

When the focus moves to another card, e.g., the current stage's card after the user finished
a long stage, the GUI may become much shorter, and the notebook, scrolled down, would show
empty space below it. So a script then scrolls the notebook, smoothly, until the card with the
focus is at the top, if its top is out of view. The script runs in a hidden output, as the one
that opens documents; a notebook that runs no scripts does not scroll.

A card whose fields all have groups shows the fields of one group (StageCard.group), e.g.,
those of one part of a system, next to what chooses the group: the card's diagram (see
screen.Diagram), a column of rows on a trunk below the hub (see diagram.py), or else a row of
the groups' names. A click on a node's row or on a name sends show_group. The diagram and the
fields are two panels, and the row of the shown group is joined to the fields' panel, as a
tab is.

The adapter keeps no value: a widget shows its part, and one event of a widget sends one
intent. Building widgets sends nothing, since the adapter ignores events while it builds. A
file explorer keeps the folder it shows; what the user picks in it is sent as an intent.

Tests and scripts reach a widget that the screen shows through control(key), e.g.,
control("pick", "x", "a") for the button of option a of x, or list them all with controls(),
and act on it as a user does: a button's click(), or a new value for a field.
"""

import html
import json
import os
import re
from dataclasses import dataclass

import ipywidgets as w
from IPython.display import Javascript

from ..controller import Intent
from ..log import LEVELS, as_text
from ..screen import (BUTTONS, CHECKBOX_LIST, DROPDOWN, MATRIX, NUMBER, OPTION_TABLE, PAGE,
                      PATH, STEP_TITLES, Message, cell_name)
from ..theme import CATEGORY_STRENGTHS, MARKS
from . import diagram as drawing
from .style import css

#: The longest summary an overview entry's tooltip shows, in characters.
SUMMARY_LENGTH = 80

#: The script that opens a document in a new browser tab, by its path relative to the
#: notebook's folder (%s, a JSON string), at the address JupyterLab gives that folder.
OPEN_SCRIPT = """(function () {
  var page = window.location.href.split(/[?#]/)[0];
  var folder = /\\.ipynb$/.test(page) ? page.slice(0, page.lastIndexOf("/") + 1)
      : page.replace(/\\/?$/, "/") + (/\\/tree\\//.test(page + "/") ? "" : "tree/");
  window.open(new URL(%s, folder).href, "_blank");
})();"""


#: The script that scrolls the notebook to the card with the focus, given its selector and a
#: margin in pixels: once the card is in the page and laid out, if its top is not within the
#: box that scrolls it, the box scrolls, smoothly, until the card is at the top.
SCROLL_SCRIPT = """(function () {
  var selector = %s, margin = %d, tries = 0;
  function scroller(element) {
    for (var box = element.parentElement; box; box = box.parentElement) {
      var style = getComputedStyle(box).overflowY;
      if ((style === "auto" || style === "scroll") && box.scrollHeight > box.clientHeight) {
        return box;
      }
    }
    return null;
  }
  function scroll() {
    var card = document.querySelector(selector);
    if (!card) {
      if (++tries < 40) { setTimeout(scroll, 50); }
      return;
    }
    var box = scroller(card), top = 0, bottom = window.innerHeight;
    if (box) {
      var view = box.getBoundingClientRect();
      top = view.top;
      bottom = view.bottom;
    }
    var at = card.getBoundingClientRect().top;
    if (at < top || at > bottom - margin) {
      card.scrollIntoView({behavior: "smooth", block: "start"});
    }
  }
  setTimeout(scroll, 100);
})();"""

#: How far, in pixels, the top of the card with the focus may be above the bottom of the
#: view before SCROLL_SCRIPT scrolls to it.
SCROLL_MARGIN_PX = 40


def _stage_class(prefix, stage):
    """Return a class of a stage's card: a prefix and the stage's name, with each character
    that a class cannot have replaced by "_"."""
    return prefix + re.sub(r"[^A-Za-z0-9_-]", "_", stage)


def _links(text):
    """Return escaped text with its web addresses as links."""
    return re.sub(r"(https?://[^\s<]+)", r'<a href="\1" target="_blank">\1</a>',
                  html.escape(text))


def _category_classes(categories):
    """Return the class of each category by name, which gives its color in the style sheet:
    pcp-cat-<i> for the i-th category."""
    return {c.name: f"pcp-cat-{i}" for i, c in enumerate(categories)}


def _plural(count, word):
    """Return a count with a word, e.g., "2 changes"."""
    return f"{count} {word}{'' if count == 1 else 's'}"


def _shown(widget):
    """Yield a widget and the widgets inside it."""
    yield widget
    for child in getattr(widget, "children", ()):
        yield from _shown(child)


def _close(widget):
    """Close a widget with its layout and style. For a widget of another package, e.g., a file
    explorer, close it and every widget inside it, but no layout or style, since the package
    may share one among its widgets (ipyfilechooser gives every explorer the same layout)."""
    if getattr(widget, "_pcp_foreign", False):
        models = list(_shown(widget))
    else:
        models = [getattr(widget, "layout", None), getattr(widget, "style", None), widget]
    for model in models:
        if isinstance(model, w.Widget):
            model.close()


@dataclass
class _Built:
    """A part of the screen as last built: the part, its widget, and the widgets its build
    made, in the order they were made."""

    part: object
    widget: object
    made: list


class Adapter:
    """The widgets of one frontend of a controller."""

    def __init__(self, controller):
        """Show the controller's screen, and send the widgets' events to it.

        Parameters
        ----------
        controller : Controller
            The controller. The adapter becomes its on_change callback.
        """
        self.controller = controller
        self.scope = f"pcp-gui-{id(self):x}"
        #: The outcome of the last intent.
        self.outcome = None
        #: The parts of the screen as last built, by key; a part is forgotten once the screen
        #: no longer shows it.
        self._parts = {}
        #: The widgets that render makes itself, e.g., the list of cards.
        self._own = []
        # While a part builds: the widgets of its last build to reuse, by name, and the
        # widgets it made
        self._reuse, self._made = {}, []
        #: The widgets that the screen no longer shows, to close at the next render (see
        #: _drop).
        self._closing = []
        #: True if the last render failed, so the next one builds every part anew.
        self._failed = False
        self._building = False
        self.root = w.VBox()
        self.root.add_class(self.scope)
        #: The paths of the documents the adapter asked the browser to open.
        self.opened = []
        #: The stages whose cards the adapter asked the browser to scroll to, and the stage
        #: of the card with the focus in the last screen.
        self.scrolled, self._focus = [], None
        # The output in which the scripts that open documents and scroll run, hidden
        self._scripts = w.Output(_dom_classes=("pcp-scripts",))
        # The style sheet is part of this GUI's widgets, so it comes and goes with them
        self._style = w.HTML(f"<style>{css(self.scope)}</style>")
        controller.on_change = self.render
        self.render(controller.screen())

    # Intents

    def send(self, intent):
        """Send an intent to the controller, show the next screen, and return the outcome."""
        if self._building:
            return None
        screen, outcome = self.controller.handle(intent)
        self.outcome = outcome
        self.render(screen)
        return outcome

    def _fire(self, widget, value):
        """Send the intent of a widget's event, if any, unless the screen dropped the widget.
        value is the new value of a "value" event."""
        if self._building or getattr(widget, "_pcp_dropped", False):
            return
        intent = widget._pcp_action(value)
        if intent is not None:
            self.send(intent)

    def _listen(self, widget, event):
        """Send a widget's events to _fire: its clicks if event is "click", or the changes of
        its value if event is "value"."""
        if event == "click":
            widget.on_click(lambda button: self._fire(button, None))
        elif event == "value":
            widget.observe(lambda change: self._fire(change["owner"], change["new"]),
                           names="value")

    def control(self, *key):
        """Return the widget that the screen shows and that sends an intent, by the intent's
        words, e.g., control("button", "Physics", "reopen"). Raise KeyError if there is none."""
        for widget in _shown(self.root):
            if getattr(widget, "_pcp_key", None) == key:
                return widget
        raise KeyError(key)

    def controls(self):
        """Return the widgets that the screen shows and that send intents, as (key, widget)
        pairs in the order of the screen (see control)."""
        return [(widget._pcp_key, widget) for widget in _shown(self.root)
                if getattr(widget, "_pcp_key", None) is not None]

    # Widgets

    def _make(self, cls, classes=(), event=None, action=None, layout=None, name=None,
              key=None, **traits):
        """Return a widget of a class, with traits, classes and layout traits.

        A widget with a name is the one of that name in the last build of the current part,
        if that one is open and has the same class, traits, layout traits and event; else,
        and for a widget without a name, it is a new widget. A key, the words of the intent
        the widget sends, names the widget and makes it a control (see control). The event,
        "click" or "value", sends the intent that action returns; action takes the new value
        of a "value" event, and None for a click, and may return None to send nothing.
        """
        classes = tuple(c for c in classes if c)
        signature = (cls, tuple(traits), tuple(layout or ()), event)
        name = key if key is not None else name
        widget = self._reuse.pop(name, None) if name is not None else None
        if widget is not None and (widget.comm is None or widget._pcp_signature != signature):
            widget = None
        if widget is not None:
            with widget.hold_sync():
                for trait, value in traits.items():
                    setattr(widget, trait, value)
                for trait, value in (layout or {}).items():
                    setattr(widget.layout, trait, value)
                widget._dom_classes = classes
        else:
            if layout:
                traits["layout"] = w.Layout(**layout)
            widget = cls(_dom_classes=classes, **traits)
            widget._pcp_signature = signature
            self._listen(widget, event)
        widget._pcp_action, widget._pcp_name, widget._pcp_key = action, name, key
        self._made.append(widget)
        return widget

    def _foreign(self, widget, key, action):
        """Add a widget of another package, e.g., a file explorer, to the current build, as a
        control that sends the intent that action returns for its new value. It is never
        reused, and once dropped, it is closed with the widgets inside it."""
        widget._pcp_foreign, widget._pcp_name = True, None
        widget._pcp_action, widget._pcp_key = action, key
        self._listen(widget, "value")
        self._made.append(widget)
        return widget

    def _html(self, text, *classes, name=None):
        """Return an HTML widget with escaped text and classes."""
        return self._make(w.HTML, classes, name=name, value=html.escape(text))

    def _pre(self, text, *classes, name):
        """Return an HTML widget that shows text as it is, e.g., a tool's output."""
        return self._make(w.HTML, classes, name=name, value=f"<pre>{html.escape(text)}</pre>")

    def _box(self, cls, children, *classes, name=None):
        """Return a box of a class with children and classes."""
        return self._make(cls, classes, name=name, children=tuple(children))

    def _button(self, label, intent, key, *classes, enabled=True, hint=""):
        """Return a button that sends an intent, named by the intent's key."""
        return self._make(w.Button, classes, "click", lambda _: intent, key=key,
                          description=label, disabled=not enabled, tooltip=hint)

    def _covered(self, text, intent, key, *classes, name, enabled=True, hint=""):
        """Return a box that shows HTML text, with a transparent button over all of it that
        sends an intent, so the box can hold more than a button's label, e.g., an option's
        name and description."""
        return self._box(w.Box, [
            self._make(w.HTML, ("pcp-covered-text",), name=(name, "text"), value=text),
            self._button("", intent, key, "pcp-cover", enabled=enabled, hint=hint)],
            "pcp-covered", *classes, name=name)

    def _text(self, name, text, placeholder, classes, intent=None, key=None, enabled=True,
              continuous=False):
        """Return a text field that sends set(name, text), or the intent that intent(text)
        makes, when a value is entered, or with each key if continuous."""
        make = intent or (lambda value: Intent.set(name, value))
        return self._make(w.Text, classes, "value", make, key=key or ("set", name), value=text,
                          placeholder=placeholder, continuous_update=continuous,
                          disabled=not enabled)

    def _drop(self, widgets):
        """Close widgets that the screen no longer shows at the next render, and ignore their
        events until then.

        The browser may still send an event to a widget that the last intent dropped: a click
        on Continue takes the focus from a text box, whose value comes first and may fold the
        card with the button; the click comes next. Closed at once, the widget's comm would be
        gone, and Jupyter would log "No such comm" for the click. The event that dropped a
        widget of another package, e.g., a file explorer, may also still be using it."""
        for widget in widgets:
            widget._pcp_dropped = True
            self._closing.append(widget)

    # The screen

    def _build(self, build, arg, last):
        """Return what build(arg) returns and the widgets it made, reusing the widgets of
        last, a list of widgets, by name. The widgets of last that it did not reuse are
        dropped."""
        outer = self._reuse, self._made
        self._reuse = {x._pcp_name: x for x in last if x._pcp_name is not None}
        self._made = []
        try:
            result, made = build(arg), self._made
        finally:
            self._reuse, self._made = outer
        reused = {id(x) for x in made}
        self._drop(x for x in last if id(x) not in reused)
        return result, made

    def _part(self, key, part, build):
        """Return the widget of a part of the screen, built again only if the part changed.

        A part with a new key, e.g., a stage card that folded, is built from new widgets, so
        the browser shows the old widgets unchanged until their parent swaps the two. A part
        whose widget was closed is built again, so the screen never shows a closed widget.
        """
        built = self._parts.get(key)
        if built is not None and built.part == part and built.widget.comm is not None:
            return built.widget
        widget, made = self._build(build, part, built.made if built is not None else ())
        self._parts[key] = _Built(part, widget, made)
        return widget

    def render(self, screen):
        """Show a screen.

        The widgets dropped by the last render are closed first, unless the screen still shows
        them. Then the parts are built, the root shows them, and the parts that the screen no
        longer shows are forgotten, with their widgets dropped.

        If a render fails, e.g., a part raises, the parts that it built and those it did not
        disagree, so the next render builds every part from new widgets, and the widgets of
        the screen shown until then are closed at the render after it."""
        if self._failed:
            self._failed = False
            self._drop(self._own)
            for built in self._parts.values():
                self._drop(built.made)
            self._own, self._parts = [], {}
        self._building = True
        try:
            shown = {id(x) for x in _shown(self.root)}
            closing, self._closing = self._closing, []
            for widget in closing:
                if id(widget) in shown:
                    # Still shown, e.g., after a render failed: closed once it no longer is
                    self._closing.append(widget)
                else:
                    _close(widget)
            (header, body), self._own = self._build(self._screen, screen, self._own)
            self.root.children = (self._style, self._scripts, header, body)
            for path in screen.open:
                self._open(path)
            self._scroll_to_focus(screen)
            shown = {id(x) for x in _shown(self.root)}
            for key, built in list(self._parts.items()):
                if id(built.widget) not in shown:
                    del self._parts[key]
                    self._drop(built.made)
        except BaseException:
            self._failed = True
            raise
        finally:
            self._building = False

    def _screen(self, screen):
        """Return the header and the body of a screen: the help, the startup panel, or the
        overview and the stage cards."""
        status = screen.status_line
        header = self._part(("header",), (screen.title, status.warnings, status.errors,
                                          screen.view), self._header)
        if screen.view == "help":
            body = self._part(("help",), (screen.help, screen.log, screen.log_level),
                              self._help)
        elif screen.phase != "ready":
            body = self._part(("startup",), (screen.phase, screen.startup, screen.title),
                              self._startup)
        else:
            overview = self._part(("overview",), screen.overview, self._overview)
            body = self._box(w.VBox, [overview] + self._cards(screen.cards), name="body")
        return header, body

    def _script(self, source):
        """Run a script in the browser, in the hidden output. The output is cleared at once,
        so the script does not run again.

        The GUI otherwise runs no JavaScript. Two scripts are the exceptions: opening a
        document in a new tab and scrolling to the card with the focus. Each does only what
        the GUI can do without, since the document is also a link and a notebook that runs no
        scripts just does not scroll; a new script must keep to that.
        """
        self._scripts.append_display_data(Javascript(source))
        self._scripts.outputs = ()

    def _scroll_to_focus(self, screen):
        """Ask the browser to scroll to the card with the focus if the focus moved to another
        card than in the last screen, and the main view shows the cards."""
        focus = next((c.stage for c in screen.cards if c.focus), None)
        if screen.view != "main" or focus is None:
            return
        moved, self._focus = self._focus is not None and focus != self._focus, focus
        if moved:
            self.scrolled.append(focus)
            selector = f".{self.scope} .{_stage_class('pcp-focus-', focus)}"
            self._script(SCROLL_SCRIPT % (json.dumps(selector), SCROLL_MARGIN_PX))

    def _open(self, path):
        """Ask the browser to open a document in a new tab, from the notebook's folder. The
        browser may block the tab, so a tool shows the document as a link too."""
        if os.path.isabs(path):
            path = os.path.relpath(path)
        self.opened.append(path)
        self._script(OPEN_SCRIPT % json.dumps(path))

    def _header(self, part):
        """Return the title and one button, on one line: Help, or the number of warnings and
        errors since the log was read, if any; both open the help, which shows the log. In
        the help, the button closes it. The status line is not shown: the cards show the
        outcome of each intent (see Controller)."""
        title, warnings, errors, view = part
        if view == "help":
            button = self._button("Close help", Intent.show("main"), ("show", "main"),
                                  hint="Go back to the stages.")
        else:
            counts = ", ".join(_plural(count, word) for count, word in
                               ((warnings, "warning"), (errors, "error")) if count)
            button = self._button(counts or "Help", Intent.show("help"), ("show", "help"),
                                  "pcp-counts" if counts else "",
                                  "pcp-counts-error" if errors else "",
                                  hint="Show the help and the log.")
        return self._box(w.HBox, [self._html(title, "pcp-title", name="title"), button],
                         "pcp-header", name="header")

    def _startup(self, part):
        phase, startup, title = part
        children = []
        if phase == "welcome":
            children.append(self._html(f"Welcome to {title}. Start reads the catalogs and "
                                       f"builds the configuration.", "pcp-description",
                                       name="welcome"))
        else:
            for item in startup.phases:
                seconds = f" ({item.seconds:.2f} s)" if item.seconds is not None else ""
                level = {"failed": "pcp-error", "done": "pcp-success"}.get(item.state,
                                                                           "pcp-info")
                children.append(self._html(f"{item.mark} {item.name}{seconds}", level,
                                           name=("phase", item.name)))
        if startup.failed:
            children.append(self._html(f"The phase {startup.failed!r} failed: "
                                       f"{startup.message}", "pcp-message", "pcp-error",
                                       name="failed"))
            if startup.details:
                children.append(self._details(startup.details))
        if phase in ("welcome", "failed"):
            children.append(self._button("Start" if phase == "welcome" else "Try again",
                                         Intent.start(), ("start",)))
        return self._box(w.VBox, children, "pcp-card", "pcp-card-body", name="startup")

    def _overview(self, overview):
        steps = []
        for entry in overview:
            if steps:
                steps.append(self._html("›", "pcp-step-separator",
                                        name=("separator", entry.stage)))
            text = f"{entry.title} {MARKS[entry.state]}" if entry.state != "upcoming" else \
                entry.title
            if entry.state == "closed":
                summary = entry.summary
                if len(summary) > SUMMARY_LENGTH:
                    summary = summary[:SUMMARY_LENGTH - 1] + "…"
                steps.append(self._button(text, Intent.button(entry.stage, "reopen"),
                                          ("entry", entry.stage), "pcp-step", "pcp-step-closed",
                                          hint=f"{summary}. Click to return to this stage."))
            else:
                steps.append(self._html(text, "pcp-step", f"pcp-step-{entry.state}",
                                        name=("step", entry.stage)))
        return self._box(w.HBox, steps, "pcp-overview", name="overview")

    def _cards(self, cards, headings=()):
        """Return the widgets of cards: a card, or a framed group of the consecutive cards
        under the same heading below the headings given. A card is a part by its stage and
        its form, and a group is named by its cards' forms, so that a card that folds or
        opens, and a group whose cards change, are new widgets, and the change reaches the
        browser with the list of cards."""
        widgets, i, depth = [], 0, len(headings)
        while i < len(cards):
            card = cards[i]
            if len(card.headings) <= depth:
                key = ("card", card.stage, card.state, card.focus)
                widgets.append(self._part(key, card, self._card))
                i += 1
                continue
            path, j = headings + (card.headings[depth],), i
            while j < len(cards) and cards[j].headings[:depth + 1] == path:
                j += 1
            forms = tuple((c.stage, c.state, c.focus) for c in cards[i:j])
            group = [self._html(path[-1], "pcp-group-title", name=("group title",) + path)]
            group += self._cards(cards[i:j], path)
            widgets.append(self._box(w.VBox, group, "pcp-group", name=("group", path, forms)))
            i = j
        return widgets

    def _card(self, card):
        stage = _stage_class("pcp-stage-", card.stage)
        if not card.focus:
            closed = card.state == "closed"
            title = (f"▸ {MARKS['closed']} {card.title}" if closed else
                     f"▸ {STEP_TITLES['active']}: {card.title}")
            # The bar's button covers it, so a click anywhere on the bar returns to the stage
            line = self._box(w.HBox, [
                self._html(title, "pcp-card-title-closed", name="title"),
                self._html(card.summary, "pcp-summary", name="summary")]
                + [self._stage_button(card.stage, b, "pcp-bar-button") for b in card.buttons],
                "pcp-card-closed-header", "pcp-bar" if card.buttons else "", name="line")
            children = [line]
            if card.message is not None:
                children.append(self._message(card.message, card=True))
            return self._box(w.VBox, children, "pcp-card", "pcp-card-closed",
                             "" if closed else "pcp-card-current", stage, name="card")
        title, buttons = f"▼ {STEP_TITLES[card.state]}: {card.title}", []
        if card.progress_text:
            buttons.append(self._html(card.progress_text, "pcp-card-progress", name="progress"))
        buttons += [self._stage_button(card.stage, b) for b in card.buttons]
        body = []
        if card.description:
            body.append(self._html(card.description, "pcp-description", name="description"))
        if len(card.categories) > len(CATEGORY_STRENGTHS):
            raise ValueError(f"The card of {card.stage!r} has {len(card.categories)} "
                             f"categories; the theme shows at most "
                             f"{len(CATEGORY_STRENGTHS)} (theme.CATEGORY_STRENGTHS).")
        if card.group:
            body.append(self._groups(card))
        else:
            body.append(self._fields(card.fields, card.categories))
        if card.tool is not None:
            body.append(self._tool(card.stage, card.tool))
        if card.message is not None:
            body.append(self._message(card.message, card=True))
        if card.prompt is not None:
            body.append(self._prompt(card.prompt))
        header = self._box(w.HBox, [self._html(title, "pcp-card-header-title", name="title"),
                                    self._box(w.HBox, buttons, name="header buttons")],
                           "pcp-card-header", name="header")
        body = self._box(w.VBox, body, "pcp-card-body", name="body")
        return self._box(w.VBox, [header, body], "pcp-card", "pcp-card-active", stage,
                         _stage_class("pcp-focus-", card.stage), name="card")

    def _question(self, text, buttons, level, name):
        """Return a question in a frame of its level's color ("info" or "danger"), with its
        buttons centered below it."""
        return self._box(w.VBox, [
            self._html(text, name=f"{name} text"),
            self._box(w.HBox, buttons, "pcp-prompt-buttons", name=f"{name} buttons")],
            "pcp-prompt", f"pcp-prompt-{level}", name=name)

    def _prompt(self, prompt):
        """Return the question of a stage card."""
        buttons = [self._stage_button(prompt.stage, b) for b in prompt.buttons]
        return self._question(prompt.text, buttons, prompt.level, "prompt")

    def _stage_button(self, stage, button, *classes):
        """Return a button of a stage, colored by its role, if any."""
        role = f"pcp-button-{button.role}" if button.role else ""
        return self._button(button.label, Intent.button(stage, button.name),
                            ("button", stage, button.name), *classes, role,
                            enabled=button.enabled, hint=button.hint)

    def _fields(self, fields, categories=(), label=True):
        """Return fields, one below the other, each a part."""
        return self._box(w.VBox, [self._part(("field", f.name), (f, categories, label),
                                             lambda p: self._field(*p)) for f in fields],
                         name="fields")

    def _message(self, message, name="message", card=False):
        """Return a message: an error or a warning in a box that looks like the questions,
        with the top edge in its color and its details if any, below its field, or centered
        in the card; another message as a line."""
        line = self._html(message.text, "pcp-message", f"pcp-{message.level}", name=name)
        alert = message.level in ("error", "warning")
        if not message.details and not alert:
            return line
        children = [line]
        if message.details:
            children.append(self._details(message.details, f"{name} details"))
        return self._box(w.VBox, children, "pcp-alert" if alert else "",
                         f"pcp-alert-{message.level}" if alert else "",
                         "pcp-alert-card" if alert and card else "", name=f"{name} box")

    def _details(self, details, name="details"):
        """Return details, e.g., a traceback, in a closed section that the user can open."""
        return self._make(w.Accordion, (), name=name,
                          children=(self._pre(details, name=f"{name} text"),),
                          titles=("Details for an issue report",), selected_index=None)

    # Groups

    def _groups(self, card):
        """Return the fields of a card whose fields all have groups: those of the group shown
        (card.group), below the node's prompt, and the messages of the other groups and the
        stage's presets below them; next to them, what chooses the group. That is the card's
        diagram, with its caption below it, the two side by side, or one above the other in a
        narrow notebook; or else a row of the groups' names above the fields."""
        fields = [f for f in card.fields if f.group == card.group]
        panel, label = [], True
        if card.diagram is not None:
            node = next(n for n in card.diagram.nodes if n.group == card.group)
            panel.append(self._html(node.prompt or node.title, "pcp-group-heading",
                                    name="heading"))
            # Below the prompt, the label of the group's one field would only repeat it
            label = not node.prompt or len(fields) > 1
        panel.append(self._fields(fields, card.categories, label))
        # A message of another group, e.g., a refusal, is shown below the panel
        panel += [self._message(f.message, ("message", f.name)) for f in card.fields
                  if f.group != card.group and f.message is not None]
        if card.presets:
            panel.append(self._html("Or start from:", "pcp-desc", "pcp-presets-label",
                                    name="presets label"))
            panel.append(self._box(w.HBox, [
                self._button(p.label, Intent.preset(card.stage, p.name),
                             ("preset", card.stage, p.name), "pcp-preset", hint=p.description)
                for p in card.presets], "pcp-presets", name="presets"))
        panel = self._box(w.VBox, panel, "pcp-group-panel", name="group panel")
        if card.diagram is None:
            return self._box(w.VBox, [self._group_names(card), panel], name="groups")
        classes = _category_classes(card.categories)
        side = [self._diagram(card.stage, card.diagram, card.categories, classes, card.group)]
        if card.diagram.caption:
            side.append(self._caption(card.diagram, classes))
        return self._box(w.HBox, [
            self._box(w.VBox, side, "pcp-diagram-side", name="diagram side"), panel],
            "pcp-diagram-view", name="groups")

    def _group_names(self, card):
        """Return a row with a button per group of a card that shows the group: its name and
        values, e.g., "Left: fast" or "Right: not set", and "changes to apply" while the ticks of
        a checkbox list differ from its value. The shown group's button is selected."""
        buttons = []
        for group in dict.fromkeys(f.group for f in card.fields):
            fields = [f for f in card.fields if f.group == group]
            text = ", ".join(f.text for f in fields if f.text) or "not set"
            if any(f.apply is not None for f in fields):
                text += " (changes to apply)"
            buttons.append(self._button(
                f"{group}: {text}", Intent.show_group(card.stage, group),
                ("show group", card.stage, group), "pcp-option",
                "pcp-selected" if group == card.group else ""))
        return self._box(w.HBox, buttons, "pcp-row", "pcp-group-names", name="group names")

    def _diagram(self, stage, diagram, categories, classes, focus):
        """Return a diagram: its hub, and below it a trunk with a row per node, each with its
        link and a transparent button over it that shows the node's group. The row of the
        group focus is joined to the panel next to the diagram, as a tab is. classes holds the
        class of each category by name (see _category_classes)."""
        links = {c.name: c.link for c in categories}
        rows = []
        for node in diagram.nodes:
            cat = classes.get(node.category, "")
            box = self._covered(
                drawing.node(node, node.group == focus), Intent.show_group(stage, node.group),
                ("show group", stage, node.group), "pcp-node", cat,
                "" if node.value else "pcp-node-unset",
                "pcp-node-focus" if node.group == focus else "", name=("node", node.group),
                hint=node.hint or f"{node.title}: click to choose.")
            rows.append(self._box(w.HBox, [
                self._make(w.HTML, ("pcp-node-link",), name=("node link", node.group),
                           value=drawing.link(cat, links.get(node.category))), box],
                "pcp-node-row", name=("node row", node.group)))
        return self._box(w.VBox, [
            self._make(w.HTML, ("pcp-hub",), name="hub", value=drawing.hub(diagram)),
            self._box(w.VBox, rows, "pcp-trunk", name="trunk")], "pcp-diagram", name="diagram")

    def _caption(self, diagram, categories):
        """Return a diagram's caption: its label, then its segments, each in its category's
        color. categories holds the class of each category by name (see _category_classes)."""
        spans = []
        for segment in diagram.caption:
            classes = ["pcp-segment"]
            if segment.category in categories:
                classes.append(categories[segment.category])
            if segment.unset:
                classes.append("pcp-segment-unset")
            spans.append(f'<span class="{" ".join(classes)}">{html.escape(segment.text)}'
                         f'</span>')
        label = (f'<span class="pcp-caption-label">{html.escape(diagram.caption_label)}'
                 f'</span>' if diagram.caption_label else "")
        return self._make(w.HTML, ("pcp-caption",), name="caption",
                          value=f"{label}<span class='pcp-caption-text'>{''.join(spans)}</span>")

    def _choices(self, field, categories, label=True):
        """Return the options of a field as cards, in one column per category in the order of
        the categories, with the category's label and description above, below the field's
        label if label. The options without a category come first, as wide cards above the
        columns, under the field's others_label if it is not "". A category whose options are
        all unavailable has no column: its options are a line of small buttons below the
        columns, which say why when clicked."""
        columns, unavailable = [], []
        classes = _category_classes(categories)
        for category in categories:
            rows = [r for r in field.options if r.category == category.name]
            if not rows:
                continue
            if all(r.valid is False and not r.selected for r in rows):
                unavailable += rows
                continue
            cards = [self._choice(field, row, classes[category.name]) for row in rows]
            header = self._make(w.HTML, ("pcp-choice-header", classes[category.name]),
                                name=("category", category.name),
                                value=f'<b title="{html.escape(category.description)}">'
                                      f'{html.escape(category.label)}</b>')
            columns.append(self._box(w.VBox, [header] + cards, "pcp-choice-column",
                                     name=("column", category.name)))
        children = [self._label(field)] if label else []
        others = [r for r in field.options if r.category not in {c.name for c in categories}]
        if others:
            header = ([self._make(w.HTML, ("pcp-choice-header",), name=("category", ""),
                                  value=f"<b>{html.escape(field.others_label)}</b>")]
                      if field.others_label else [])
            children.append(self._box(w.VBox, header + [self._choice(field, row, "")
                                                        for row in others],
                                      "pcp-choice-column", "pcp-choice-others",
                                      name=("column", "")))
        if columns:
            children.append(self._make(
                w.GridBox, ("pcp-choice-columns",), name="columns",
                layout=dict(grid_template_columns=f"repeat({len(columns)}, minmax(0, 1fr))"),
                children=tuple(columns)))
        if unavailable:
            children.append(self._box(w.HBox, [
                self._html("Not available with the earlier choices:", "pcp-desc",
                           name="unavailable note")]
                + [self._option(field, row) for row in unavailable],
                "pcp-row", "pcp-unavailable-row", name="unavailable"))
        return self._box(w.VBox, children, name="choices")

    def _choice(self, field, row, cat):
        """Return an option as a card: its text and description, in the color of its
        category's class cat, or "", with a transparent button over it that picks the
        option."""
        state = ("pcp-selected" if row.selected else "pcp-invalid" if row.valid is False
                 else "pcp-undecided" if row.valid is None else "")
        hint = row.reason or row.description or ""
        if row.valid is False and not row.reason:
            hint = (hint + " (not available: click to see why)").strip()
        text = f"<div class='pcp-choice-name'>{html.escape(row.text)}</div>"
        if row.description:
            text += f"<div class='pcp-choice-desc'>{html.escape(row.description)}</div>"
        return self._covered(text, Intent.pick(field.name, row.text),
                             ("pick", field.name, row.text), "pcp-choice", state, cat,
                             name=("choice", row.text), enabled=field.editable, hint=hint)

    # Fields

    def _field(self, field, categories=(), label=True):
        """Return a field, with its label if label, and a note of its implied value and its
        message below it. A field of buttons whose options have categories is cards in one
        column per category (see _choices)."""
        if field.kind == BUTTONS and categories and any(r.category for r in field.options):
            body = self._choices(field, categories, label)
        elif field.kind == BUTTONS:
            body = self._buttons_field(field, label)
        elif field.kind == DROPDOWN:
            body = self._dropdown_field(field)
        elif field.kind == CHECKBOX_LIST:
            body = self._checks(field, label)
        elif field.kind == OPTION_TABLE:
            body = self._list_field(field)
        elif field.kind == MATRIX:
            body = self._matrix_field(field)
        elif field.kind == PATH and field.editable:
            body = self._path_field(field)
        else:
            body = self._text_field(field)
        children = [body]
        if field.implied and field.kind in (BUTTONS, OPTION_TABLE, CHECKBOX_LIST):
            children.append(self._html(f"Only {field.implied} is available.", "pcp-implied",
                                       name="implied"))
        if field.message is not None:
            children.append(self._message(field.message))
        return self._box(w.VBox, children, "pcp-field", name="field")

    def _label(self, field):
        """Return the label of a field."""
        return self._html(field.label, "pcp-label", name="label")

    def _option(self, field, row):
        state = ("pcp-selected" if row.selected else "pcp-invalid" if row.valid is False
                 else "pcp-undecided" if row.valid is None else "")
        hint = row.reason or row.description or ""
        if row.valid is False and not row.reason:
            hint = (hint + " (not available: click to see why)").strip()
        return self._button(row.text, Intent.pick(field.name, row.text),
                            ("pick", field.name, row.text), "pcp-option", state,
                            enabled=field.editable, hint=hint)

    def _use(self, field, key, value, hint):
        """Return a button that sets a field to a value, e.g., its implied value, sent with
        the key (key, the field's name)."""
        return self._button(f"Use {value}", Intent.set(field.name, value), (key, field.name),
                            "pcp-implied", enabled=field.editable, hint=hint)

    def _buttons_field(self, field, label=True):
        options = [self._option(field, row) for row in field.options]
        return self._box(w.HBox, ([self._label(field)] if label else [])
                         + [self._box(w.HBox, options, name="options")], "pcp-row", name="body")

    def _dropdown_field(self, field):
        options = tuple(row.text for row in field.options)
        dropdown = self._make(
            w.Dropdown, (), "value",
            lambda new: Intent.pick(field.name, new) if new is not None else None,
            key=("pick", field.name), options=options, value=field.text or None,
            disabled=not field.editable)
        children = [self._label(field), dropdown]
        if field.unavailable:
            children.append(self._html(f"{_plural(field.unavailable, 'unavailable option')} "
                                       f"not listed", "pcp-desc", name="unavailable"))
        return self._box(w.HBox, children, "pcp-row", name="body")

    def _list_field(self, field):
        """Return a table of options: the label, the value if there is one, and what the list
        leaves out, on one line, above a dim line; a search box for a long list; then the
        options, each with its description."""
        title = [self._label(field)]
        if field.text:
            title.append(self._html(field.text, "pcp-value", name="value"))
        children = [self._box(w.HBox, title + self._list_tools(field), "pcp-row",
                              "pcp-list-tools", "pcp-list-title", name="row")]
        if field.search or field.total > PAGE:
            children.append(self._box(w.HBox, [self._search(field)], "pcp-list-tools",
                                      name="tools"))
        cells = []
        for row in field.options:
            cells.append(self._option(field, row))
            cells.append(self._html(row.description, "pcp-desc", name=("description", row.text)))
        children.append(self._box(w.GridBox, cells, "pcp-table", name="table"))
        children += self._page(field)
        return self._box(w.VBox, children, name="body")

    def _checks(self, field, label=True):
        """Return a checkbox list: its label and value if label, a search box for a long list,
        then one option per line, its description below it, and what the list leaves out.

        While the ticks differ from the value, an option that is ticked has a button on its
        line, "Finalize selection (N)", which applies all the ticks: the option the user
        ticked last of those still ticked (Apply.last), else the first ticked option. It is
        where the user looks, and it appears without moving the lines below it. If the ticks
        cannot be applied, the button is disabled and the reason is below that line. Without
        a ticked option on the screen, e.g., after a search or once all are unticked, the
        Finalize question is below the list."""
        draft = field.apply
        ticked = [r.text for r in field.options if r.ticked]
        last = (draft.last if draft is not None and draft.last in ticked else
                ticked[0] if ticked else None)
        inline = draft is not None and last is not None
        children = []
        if label:
            title = [self._label(field)]
            if field.text:
                title.append(self._html(field.text, "pcp-value", name="value"))
            children.append(self._box(w.HBox, title, "pcp-row", "pcp-list-title", name="title"))
        if field.search or field.total > PAGE:
            children.append(self._search(field))
        for row in field.options:
            check = self._make(
                w.Checkbox, ("pcp-check", "pcp-invalid" if row.valid is False else ""),
                "value", lambda _, text=row.text: Intent.toggle(field.name, text),
                key=("toggle", field.name, row.text), value=row.ticked, description=row.text,
                indent=False, disabled=not field.editable,
                tooltip=row.reason or row.description)
            line = [check]
            if inline and row.text == last:
                line = [self._box(w.HBox, [check, self._button(
                    f"Finalize selection ({draft.ticked})", Intent.apply(field.name),
                    ("apply", field.name), "pcp-button-safe" if draft.allowed else "",
                    "pcp-finalize", enabled=draft.allowed,
                    hint=draft.reason or "Use the ticked options.")],
                    "pcp-row", name=("finalize line", row.text))]
            if row.description:
                line.append(self._html(row.description, "pcp-desc", "pcp-check-desc",
                                       name=("description", row.text)))
            if inline and row.text == last and not draft.allowed:
                line.append(self._message(Message(draft.level, draft.reason), "finalize reason"))
            children.append(self._box(w.VBox, line, "pcp-check-line", name=("line", row.text)))
        tools = self._list_tools(field) + self._page(field)
        if tools:
            # Below the options, which come first
            children.append(self._box(w.HBox, tools, "pcp-list-tools", name="row"))
        if draft is not None and not inline:
            children.append(self._apply(field))
        return self._box(w.VBox, children, name="body")

    def _list_tools(self, field):
        """Return what a list leaves out, if it leaves some out: the counts, and the button
        that shows or hides the unavailable options."""
        tools = []
        if field.counts:
            tools.append(self._html(field.counts, "pcp-desc", name="counts"))
        if field.unavailable:
            label = ("Hide unavailable" if field.show_unavailable else
                     f"Show {field.unavailable} unavailable")
            tools.append(self._button(label, Intent.unavailable(field.name),
                                      ("unavailable", field.name), "pcp-link",
                                      hint="Unavailable options are excluded by the earlier "
                                           "choices; click one to see why."))
        return tools

    def _search(self, field):
        """Return the search box of a list."""
        return self._text(field.name, field.search, 'Search; "quoted words" must all occur',
                          ("pcp-search",), lambda text: Intent.search(field.name, text),
                          ("search", field.name), continuous=True)

    def _page(self, field):
        """Return the button that shows all of a long list or a page of it, if it has one."""
        shown = len(field.options)
        if shown < field.total or field.total > PAGE:
            label = f"Show all {field.total}" if shown < field.total else "Show fewer"
            return [self._button(label, Intent.page(field.name), ("page", field.name),
                                 "pcp-link")]
        return []

    def _apply(self, field):
        """Return the question of a checkbox list whose ticks differ from its value, framed
        as the other questions: Finalize selection, green, in a blue frame if the ticks can be
        applied, and else disabled, with the reason, in a red frame for ticks that conflict
        or a blue one for a hint, e.g., that no option is ticked."""
        apply = field.apply
        button = self._button(f"Finalize selection ({apply.ticked})",
                              Intent.apply(field.name), ("apply", field.name),
                              "pcp-button-safe" if apply.allowed else "",
                              enabled=apply.allowed, hint=apply.reason)
        if apply.allowed:
            return self._question("Finalize the selection to use the ticked options.", [button],
                                  "info", "apply")
        return self._question(apply.reason, [button],
                              "danger" if apply.level == "error" else "info", "apply")

    def _text_field(self, field):
        kind = "pcp-number" if field.kind == NUMBER else "pcp-text"
        children = [self._label(field),
                    self._text(field.name, field.text, field.hint, (kind,),
                               enabled=field.editable)]
        if field.implied:
            children.append(self._use(field, "use", field.implied,
                                      "The earlier choices imply this value."))
        if field.suggested:
            children.append(self._use(field, "suggest", field.suggested,
                                      "Suggested from the earlier choices."))
        return self._box(w.HBox, children, "pcp-row", name="body")

    def _path_field(self, field):
        """Return a file explorer that sets a path field, open until a path is chosen, or,
        without ipyfilechooser, a text field that says how to get the explorer."""
        try:
            from ipyfilechooser import FileChooser
        except ImportError:
            return self._box(w.VBox, [
                self._text_field(field),
                self._html("Type the path. For a file explorer, install the package "
                           "ipyfilechooser in this notebook's environment.", "pcp-desc",
                           name="path note")], name="path")
        folder, name = field.folder or os.getcwd(), ""
        if field.text:
            folder, name = os.path.split(field.text)
        options = dict(path=folder if os.path.isdir(folder) else os.getcwd(), filename=name,
                       title=field.hint, select_default=bool(field.text), show_hidden=False)
        if field.path == "new":
            options.update(new_only=True, filename_placeholder="Enter a new name")
        elif field.path == "existing":
            options.update(existing_only=True)
        if field.pattern:
            options["filter_pattern"] = field.pattern
        chooser = self._foreign(FileChooser(**options), ("browse", field.name),
                                lambda value: Intent.set(field.name, value or ""))
        if not field.text:
            # ipyfilechooser 0.6 opens its folder listing only through this method
            chooser._show_dialog()
        children = [self._label(field), chooser]
        if field.suggested:
            children.append(self._use(field, "suggest", field.suggested,
                                      "Suggested from the earlier choices."))
        return self._box(w.VBox, children, name="path")

    def _matrix_field(self, field):
        cells = [self._html("", name="corner")]
        cells += [self._html(c, "pcp-desc", name=("column", c)) for c in field.columns]
        for row, values in zip(field.rows, field.cells):
            cells.append(self._html(row, "pcp-desc", name=("row", row)))
            for j, value in enumerate(values, start=1):
                cells.append(self._text(cell_name(field.name, row, j), value, "",
                                        ("pcp-number",)))
        grid = self._make(w.GridBox, ("pcp-matrix",), name="matrix", layout=dict(
            grid_template_columns=f"repeat({len(field.columns) + 1}, minmax(0, 1fr))"),
            children=tuple(cells))
        return self._box(w.VBox, [self._label(field), grid], name="body")

    # Tools, the log and the help

    def _tool(self, stage, tool):
        """Return a tool's fields, then its panel, a plain section: the tool's title and
        state, its output, result and links, and its actions centered below, green."""
        inputs = [self._part(("field", f.name), f, self._field) for f in tool.fields]
        actions = [self._button(b.label, Intent.run_tool(stage, b.name), ("run", stage, b.name),
                                "pcp-button-safe", enabled=b.enabled, hint=b.hint)
                   for b in tool.actions]
        if tool.can_cancel:
            actions.append(self._button("Cancel", Intent.cancel_tool(stage), ("cancel", stage)))
        children = [self._html(f"{tool.title}: {tool.state}", "pcp-tool-title",
                               name="tool title")]
        if tool.log:
            children.append(self._pre("\n".join(tool.log), "pcp-log", name="tool log"))
        if tool.result:
            level = "pcp-success" if tool.result_ok else "pcp-error"
            children.append(self._html(tool.result, "pcp-message", level, name="tool result"))
            if tool.details:
                children.append(self._details(tool.details, "tool details"))
        for text, path in tool.links:
            target = html.escape(path)
            # A relative path opens from the notebook's folder; an absolute one is shown
            link = (f'<a href="{target}" target="_blank">{html.escape(text)}</a>: {target}'
                    if not path.startswith("/") else f"{html.escape(text)}: {target}")
            children.append(self._make(w.HTML, (), name=("link", text), value=link))
        children.append(self._box(w.HBox, actions, "pcp-prompt-buttons", name="tool actions"))
        panel = self._box(w.VBox, children, "pcp-tool", name="tool panel")
        return self._box(w.VBox, inputs + [panel], name="tool")

    def _help(self, part):
        """Return the help, then the log: its level, its records, and its text to copy."""
        text, records, level = part
        log = as_text(records)
        return self._box(w.VBox, [
            self._make(w.HTML, (), name="help text",
                       value=f"<div>{_links(text)}</div>".replace("\n", "<br>")),
            self._html("Log", "pcp-section", name="log title"),
            self._make(w.ToggleButtons, (), "value", Intent.log_level, key=("level",),
                       options=tuple(LEVELS), value=level, description="Level:"),
            self._pre(log or "No records.", "pcp-log", name="log"),
            self._html("The log as text, to select and copy into an issue report:",
                       "pcp-desc", name="copy note"),
            self._make(w.Textarea, ("pcp-copy",), name="copy", value=log, disabled=False)],
            name="help")
