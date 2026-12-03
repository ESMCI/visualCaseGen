# Explore CESM compsets

Pick components step by step. The Z3 constraint solver keeps your choices consistent —
only options that are compatible with everything you have already chosen are shown.

:::{admonition} Requires a running server
:class: note

This page talks to a local `vcg explore` server. Start one in a terminal:

```bash
vcg explore --cesmroot /path/to/CESM
```

Install the server dependencies first if needed: `pip install 'visualCaseGen[server]'`.
:::

<div id="vcg-explorer" data-api="http://localhost:8765"></div>

<link rel="stylesheet" href="_static/vcg_explorer.css">
<script src="_static/vcg_explorer.js"></script>

---

## How it works

Each selection is sent to the server, which replays all prior choices in a fresh
{class}`ProConPy.kernel.session.Session` and uses Z3 to decide which options are still
valid for the next variable. The server holds no session state — the browser sends the
full history with each request.

To back up: click any chip in the breadcrumb above the form. That drops everything
from that stage onward and re-queries the server.

When all required stages are filled in, the compset long name appears below the form.
Copy it into a `create_newcase` call or into the CrocoDash `compset:` key.
