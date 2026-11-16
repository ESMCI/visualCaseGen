"""Frontends of a session, i.e., what a user sees of a session and how the user changes it.

The frontends consist of:
 - screen: what the user sees, as plain data (the Screen), and the hooks an application fills.
 - controller: what the user can do, as intents, which the controller turns into calls of
   the views and into the next Screen.
 - tools: programs that a stage runs, and the runner that runs them in the background.
 - startup: the named phases that start a session.
 - log: the log of one frontend.
 - theme: the colors, spacing, font sizes and widths that every adapter renders.
 - adapters, which show a Screen with a toolkit and turn the user's actions into intents:
   text (lines of text) and ipywidgets (widgets in a notebook).
Only the ipywidgets adapter imports a user-interface library.
"""
