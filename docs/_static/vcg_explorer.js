/**
 * vcg_explorer.js — interactive CESM case explorer driven by the vCG kernel server.
 *
 * Stateless design: the browser owns the full assignment history. Each user action
 * sends POST /vcg/step with the history + the new assignment; the server replays and
 * returns the new pipeline state. Reverting a stage just removes that stage's
 * assignments from the history and re-posts.
 *
 * Requires: a running vcg explore server (default http://localhost:8765).
 * Usage: include this script on the explore page; it looks for id="vcg-explorer".
 */

(function () {
  "use strict";

  const DEFAULT_API = "http://localhost:8765";

  /* ── State ───────────────────────────────────────────────────────────────── */

  // List of {var, value, stage} — the user's confirmed choices in order.
  let history = [];
  // The last full response from /vcg/step.
  let lastResp = null;
  // API base URL (overridable via data-api attribute on the root div).
  let apiBase = DEFAULT_API;

  /* ── DOM helpers ─────────────────────────────────────────────────────────── */

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") node.className = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    for (const c of children) {
      if (typeof c === "string") node.appendChild(document.createTextNode(c));
      else if (c) node.appendChild(c);
    }
    return node;
  }

  /* ── API ─────────────────────────────────────────────────────────────────── */

  async function step(newAssign) {
    const body = {
      assignments: history.map(({ var: v, value }) => ({ var: v, value })),
    };
    if (newAssign) body.assign = newAssign;

    const resp = await fetch(`${apiBase}/vcg/step`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!resp.ok) throw new Error(`Server error ${resp.status}`);
    return resp.json();
  }

  async function checkServer() {
    try {
      const r = await fetch(`${apiBase}/vcg/health`);
      return r.ok;
    } catch {
      return false;
    }
  }

  /* ── Rendering ───────────────────────────────────────────────────────────── */

  function renderStatus(root, msg, isError) {
    root.innerHTML = "";
    root.appendChild(
      el(
        "div",
        { class: `vcg-status ${isError ? "vcg-error" : "vcg-info"}` },
        msg
      )
    );
  }

  function renderBreadcrumb(root, resp) {
    const closed = resp.stages.filter((s) => s.status === "closed");
    if (!closed.length) return;
    const crumbs = el("div", { class: "vcg-breadcrumb" });
    closed.forEach((stage) => {
      stage.variables.forEach((v) => {
        if (!v.value) return;
        const chip = el(
          "span",
          {
            class: "vcg-chip",
            title: `Click to go back to ${stage.name}`,
            onclick: () => revertTo(stage.name),
          },
          `${v.label || v.name}: ${v.value}`
        );
        crumbs.appendChild(chip);
      });
    });
    root.appendChild(crumbs);
  }

  function renderActiveStage(root, resp) {
    const active = resp.stages.find((s) => s.status === "active");
    if (!active) {
      renderComplete(root, resp);
      return;
    }

    const form = el("div", { class: "vcg-stage" });
    form.appendChild(el("h3", { class: "vcg-stage-name" }, active.name));

    active.variables.forEach((v) => {
      const validOpts = v.options.filter((o) => o.valid !== false);
      if (!validOpts.length) return;

      const group = el("div", { class: "vcg-var-group" });
      group.appendChild(
        el("label", { class: "vcg-label", for: `vcg-${v.name}` }, v.label || v.name)
      );

      const select = el("select", {
        id: `vcg-${v.name}`,
        class: "vcg-select",
        onchange: async (e) => {
          const value = e.target.value;
          if (!value) return;
          await assign(v.name, value, active.name);
        },
      });
      select.appendChild(el("option", { value: "" }, "— choose —"));
      validOpts.forEach((o) => {
        const opt = el("option", { value: o.value }, o.value);
        if (o.valid === null) opt.className = "vcg-undecided";
        select.appendChild(opt);
      });
      if (v.value) select.value = v.value;

      group.appendChild(select);
      form.appendChild(group);
    });

    root.appendChild(form);
  }

  function renderComplete(root, resp) {
    const box = el("div", { class: "vcg-complete" });
    box.appendChild(el("h3", {}, "Configuration complete"));

    if (resp.lname) {
      box.appendChild(el("p", { class: "vcg-lname-label" }, "Compset long name:"));
      const code = el("code", { class: "vcg-lname" }, resp.lname);
      const pre = el("pre", { class: "vcg-lname-block" });
      pre.appendChild(code);
      box.appendChild(pre);
    }

    box.appendChild(
      el(
        "button",
        { class: "vcg-btn", onclick: () => resetAll(root.parentElement) },
        "Start over"
      )
    );
    root.appendChild(box);
  }

  function render(root, resp) {
    root.innerHTML = "";
    renderBreadcrumb(root, resp);
    renderActiveStage(root, resp);
  }

  /* ── Actions ─────────────────────────────────────────────────────────────── */

  async function assign(varName, value, stageName) {
    const root = document.getElementById("vcg-explorer-body");
    try {
      const resp = await step({ var: varName, value });
      if (resp.accepted) {
        history.push({ var: varName, value, stage: stageName });
        lastResp = resp;
        render(root, resp);
      } else {
        const warn = el("p", { class: "vcg-warn" }, `Invalid: ${resp.reason || "unknown"}`);
        root.prepend(warn);
      }
    } catch (err) {
      renderStatus(root, `Could not reach the vCG server: ${err.message}`, true);
    }
  }

  async function revertTo(stageName) {
    const idx = history.findIndex((h) => h.stage === stageName);
    if (idx < 0) return;
    history = history.slice(0, idx);
    const root = document.getElementById("vcg-explorer-body");
    try {
      const resp = await step();
      lastResp = resp;
      render(root, resp);
    } catch (err) {
      renderStatus(root, `Could not reach the vCG server: ${err.message}`, true);
    }
  }

  async function resetAll(container) {
    history = [];
    await init(container);
  }

  /* ── Init ─────────────────────────────────────────────────────────────────── */

  async function init(container) {
    container.innerHTML = "";
    const body = el("div", { id: "vcg-explorer-body" });
    container.appendChild(body);

    const ok = await checkServer();
    if (!ok) {
      renderStatus(
        body,
        "⚠ No vCG server found at " +
          apiBase +
          ".\n\nStart one with:  vcg explore --cesmroot /path/to/CESM",
        true
      );
      return;
    }

    try {
      const resp = await step();
      lastResp = resp;
      render(body, resp);
    } catch (err) {
      renderStatus(body, `Error: ${err.message}`, true);
    }
  }

  /* ── Entry point ─────────────────────────────────────────────────────────── */

  document.addEventListener("DOMContentLoaded", () => {
    const container = document.getElementById("vcg-explorer");
    if (!container) return;
    apiBase = container.dataset.api || DEFAULT_API;
    init(container);
  });
})();
