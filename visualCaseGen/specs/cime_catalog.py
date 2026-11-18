"""CIME's catalogs, read once into plain data for the CESM variables and tables.

The catalog consists of:
 - the component models of each class, their physics and the options of each physics, from
   the config_component.xml files.
 - the compsets, from the config_compsets.xml files, each as its start time and, per class, a
   model, a physics and a list of options. The start times are ordered by the number of
   compsets that use them.
 - the resolutions and the default-grid rules, from modelgrid_aliases_nuopc.xml.
 - the component grids that a custom grid can use, from component_grids_nuopc.xml.
 - the machines that CESM is ported to, and the machine it runs on.
Each part records the files it was read from, with a hash of their content, so that the
tables can say where their rows come from.
"""

import collections
import csv
import datetime
import hashlib
import os
import re
import subprocess
from pathlib import Path

#: The component classes, in the order of a compset long name.
CLASSES = ("ATM", "LND", "ICE", "OCN", "ROF", "GLC", "WAV")

#: The grid value that stands for no grid.
NULL = "null"

#: The physics that a long name writes as "CAM", e.g., "CAM%SCAM".
SPECIALIZED = "Specialized"


def sorted_branches(regex):
    """Return a regex with its branches, i.e., its parts between "|", sorted and each written
    once, e.g., "_DOCN|_DATM|_DOCN" gives "_DATM|_DOCN". A regex with a group is returned as it
    is, since a "|" inside a group does not separate branches."""
    if not regex or "(" in regex:
        return regex
    return "|".join(sorted(set(regex.split("|"))))


def unknown_grids(grids, known, separator):
    """Return the grids of a resolution entry that are not component grids, each as a text
    "name value", sorted.

    A grid can join several component grids with CIME's separator, e.g., "ais8:gris4" for two
    ice sheets, and is known when each of them is a component grid. The grid "null" is known,
    and a grid with no text, e.g., an empty element, is not.

    Parameters
    ----------
    grids : dict of str to str or None
        The entry's grids by CIME's grid name, e.g., {"atm": "0.9x1.25", "glc": "ais8:gris4"}.
    known : set of str
        The component grids.
    separator : str
        CIME's grid separator, ":".
    """
    def is_known(value):
        return value == NULL or (bool(value) and all(p in known for p in value.split(separator)))

    return sorted(f"{name} {value}" for name, value in grids.items() if not is_known(value))


def physics_text(physics):
    """Return the text of a physics in a compset long name."""
    return "CAM" if physics == SPECIALIZED else physics


def _hash(path):
    """Return the first 12 hex digits of the sha256 of a file's content."""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


def _git(root, *args):
    """Return the output of a git command in a directory, or "" if it fails."""
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                                text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def describe_tree(root):
    """Return the commit of a git tree, with " (dirty)" if its tracked files have changes.

    Changes inside submodules are not looked at, since that takes seconds on a CESM tree.
    """
    commit = _git(root, "describe", "--tags", "--always") or "no git"
    status = _git(root, "status", "--porcelain", "-uno", "--ignore-submodules=all")
    return commit + (" (dirty)" if status else "")


def changes_hash(root):
    """Return a hash of the changes of a git tree, i.e., of git diff HEAD and of the untracked
    files, or "" if there are none."""
    digest = hashlib.sha256()
    diff = _git(root, "diff", "HEAD")
    digest.update(diff.encode())
    untracked = _git(root, "ls-files", "--others", "--exclude-standard").splitlines()
    for name in sorted(untracked):
        digest.update(name.encode())
        try:
            digest.update(Path(root, name).read_bytes())
        except OSError:
            pass
    return digest.hexdigest()[:12] if diff or untracked else ""


Compset = collections.namedtuple("Compset", ["alias", "lname", "inittime", "components",
                                             "source"])
Compset.__doc__ = """A catalog compset: its alias, long name and start time, and, per class, a
(model, physics, options) triple. The source is the file it was read from."""

Entry = collections.namedtuple("Entry", ["alias", "compset", "not_compset", "grids", "mask"])
Entry.__doc__ = """A resolution entry: its alias, the regexes that a compatible compset matches
(compset) and does not match (not_compset), its explicit grids by CIME's grid name, e.g.,
{"atm": "0.9x1.25", "ocnice": "tx2_3v2"}, and its mask grid or None."""


class Catalog:
    """CIME's catalogs, read from an initialized CIME_interface.

    Parameters
    ----------
    cime : CIME_interface
        The interface to CIME, already initialized.
    """

    def __init__(self, cime):
        self.cime = cime
        self.root = Path(cime.srcroot)
        self.date = datetime.date.today().isoformat()
        self.tag = describe_tree(self.root)
        self.models = {c: list(cime.models[c]) for c in CLASSES}
        self.physics = {m: list(cime.comp_phys.get(m, [])) for c in CLASSES
                        for m in self.models[c]}
        # An option with "_" in its name, e.g., DOCN's SST_AQUAP, is invalid.
        self.options = {p: [o for o in cime.comp_options.get(p, []) if "_" not in o]
                        for ps in self.physics.values() for p in ps}
        # How many options each model takes (CIME's modifier_mode):
        # "1" exactly one, "+" one or more, "?" at most one, "*" any number
        self.modifier_modes = {m: cime.modifier_modes.get(m, "*") for c in CLASSES
                               for m in self.models[c]}
        self._read_files()
        self._read_compsets()
        self._read_resolutions()
        # CIME_interface joins sets of regexes into a domain's conditions, in an order that
        # changes from one run to the next, so the branches are sorted
        self.domains = {
            name: {d: grid._replace(compset_constr=sorted_branches(grid.compset_constr),
                                    not_compset_constr=sorted_branches(grid.not_compset_constr))
                   for d, grid in domains.items()}
            for name, domains in cime.domains.items()}
        self.option_order = {c: self._option_order(c) for c in CLASSES}
        self.machines, self.machine = list(cime.machines), cime.machine

    def _read_files(self):
        """Find the files that the catalog is read from."""
        files = self.cime._files
        self.component_files = {}
        for c in CLASSES:
            for model in self.models[c]:
                path = files.get_value(f"CONFIG_{c}_FILE", {"component": model})
                if path and os.path.exists(path):
                    self.component_files[model] = os.path.normpath(path)
        grids_file = os.path.normpath(self.cime._grids_obj.filename)
        # The grids file includes the files of the resolutions and the component grids
        with open(grids_file) as f:
            included = [os.path.normpath(Path(grids_file).parent / name)
                        for name in re.findall(r'href="([^"]+)"', f.read())]

        def find(prefix):
            return next((p for p in included if Path(p).name.startswith(prefix)), grids_file)

        self.resolutions_file = find("modelgrid_aliases")
        self.component_grids_file = find("component_grids")

    def provenance(self, paths):
        """Return the provenance of rows read from files: each file relative to CESMROOT with
        the hash of its content, then the CESM tag and the date.

        Parameters
        ----------
        paths : list of str
            The files, as absolute paths.
        """
        names = [f"{os.path.relpath(p, self.root)} sha256:{_hash(p)}"
                 for p in sorted(set(paths))]
        return "; ".join(names + [f"CESM {self.tag}", f"read {self.date}"])

    def header(self):
        """Return a description of the sources: CESMROOT, the commits of CESM, ccs_config and
        cime, and that of visualCaseGen with a hash of its changes."""
        here = Path(__file__).resolve().parents[2]
        lines = [f"CESMROOT: {self.root}"]
        for name, root in (("cesm", self.root), ("ccs_config", self.root / "ccs_config"),
                           ("cime", self.root / "cime")):
            lines.append(f"{name}: {describe_tree(root)}")
        changes = changes_hash(here)
        lines.append(f"visualCaseGen: {describe_tree(here)}"
                     + (f", changes sha256:{changes}" if changes else ""))
        lines.append(f"read: {self.date}")
        return "\n".join(lines)

    def _split_token(self, c, token):
        """Return the (model, physics, options) of a component token of a long name, e.g.,
        "CLM50%SP" gives ("clm", "CLM50", ["SP"])."""
        physics, *options = token.split("%")
        if physics == "CAM":
            physics = SPECIALIZED
        model = next((m for m in self.models[c] if physics in self.physics[m]), None)
        if model is None:
            raise ValueError(f"No {c} model has the physics {physics!r} of {token!r}.")
        return model, physics, options

    def _read_compsets(self):
        """Read the compsets that create_newcase accepts. The others are kept in rejected,
        each with CIME's reason, e.g., a compset that gives a model an option its description
        does not list (see CIME_interface.description_problem)."""
        files = self.cime._files
        sources = {}
        self.compsets, self.rejected = [], []
        for alias, compset in self.cime.compsets.items():
            tokens = compset.lname.split("_")
            components = {}
            for i, c in enumerate(CLASSES):
                components[c] = self._split_token(c, tokens[i + 1])
            problems = [p for p in (self.cime.description_problem(components[c][0],
                                                                  compset.lname)
                                    for c in CLASSES) if p]
            if problems:
                self.rejected.append((alias, problems[0]))
                continue
            if compset.model not in sources:
                sources[compset.model] = os.path.normpath(
                    files.get_value("COMPSETS_SPEC_FILE", {"component": compset.model}))
            self.compsets.append(Compset(alias, compset.lname, tokens[0], components,
                                         sources[compset.model]))
        self.supported_grids = {a: list(g) for a, g in self.cime.sci_supported_grids.items()}
        # The start times, the most used first, e.g., 2000 before HIST and 1850
        uses = collections.Counter(s.inittime for s in self.compsets)
        self.inittimes = sorted(uses, key=lambda t: -uses[t])

    def _read_resolutions(self):
        """Read the default-grid rules and the resolution entries.

        An entry is dropped when one of its grids is not a component grid (see unknown_grids).
        All entries are also kept in file order, each with whether it is dropped, since CIME
        uses the first entry of an alias that is compatible with the compset, dropped or not.
        """
        from CIME.XML.grids import GRID_SEP

        g = self.cime._grids_obj
        grids = g.get_child("grids")
        defaults = g.get_child("model_grid_defaults", root=grids)
        self.defaults = [(g.get(n, "name"), g.get(n, "compset"), g.text(n))
                         for n in g.get_children("grid", root=defaults)]
        known = {name for domains in self.cime.domains.values() for name in domains}
        self.entries, self.dropped, self.all_entries = [], [], []
        for node in g.get_children("model_grid", root=grids):
            parts = {g.get(n, "name"): g.text(n) for n in g.get_children("grid", root=node)}
            mask = g.get_optional_child("mask", root=node)
            entry = Entry(g.get(node, "alias"), g.get(node, "compset"),
                          g.get(node, "not_compset"), parts,
                          g.text(mask) if mask is not None else None)
            unknown = unknown_grids(parts, known, GRID_SEP)
            if unknown:
                self.dropped.append((entry, "grids not in the component grids: "
                                     + ", ".join(unknown)))
            else:
                self.entries.append(entry)
            self.all_entries.append((entry, bool(unknown)))

    def unreachable_entries(self):
        """Return the entries that an earlier entry with the same alias and the same regexes
        hides, since the first compatible entry of an alias is the one used."""
        seen, result = set(), []
        for e, dropped in self.all_entries:
            key = (e.alias, e.compset, e.not_compset)
            if key in seen and not dropped:
                result.append(e)
            seen.add(key)
        return result

    def _option_order(self, c):
        """Return the options of a class in the order a long name writes them.

        The order is that of the config_component.xml files, changed where a compset writes
        two options the other way round.
        """
        base = []
        for model in self.models[c]:
            for physics in self.physics[model]:
                for option in self.options[physics]:
                    if option not in base:
                        base.append(option)
        before = collections.defaultdict(set)
        for compset in self.compsets:
            options = compset.components[c][2]
            for i, option in enumerate(options):
                before[option].update(options[:i])
        order = []
        while len(order) < len(base):
            # The first option, in the files' order, whose options to precede are all placed
            option = next((o for o in base if o not in order and before[o] <= set(order)), None)
            if option is None:
                raise ValueError(f"The compsets write the {c} options in contradicting orders.")
            order.append(option)
        return order

    def write_csv(self, directory):
        """Write the catalog as CSV files, one per part, and the sources as SOURCES.txt.

        Parameters
        ----------
        directory : str or Path
            The directory to write into. It is created if needed.
        """
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)

        def write(name, header, rows):
            with open(directory / name, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(header)
                writer.writerows(rows)

        write("compsets.csv", ["alias", "lname", "inittime"]
              + [f"{c} {x}" for c in CLASSES for x in ("model", "physics", "options")]
              + ["source"],
              [[s.alias, s.lname, s.inittime]
               + [x for c in CLASSES for x in (s.components[c][0], s.components[c][1],
                                                "|".join(s.components[c][2]))]
               + [os.path.relpath(s.source, self.root)] for s in self.compsets])
        names = ["atm", "lnd", "ocnice", "rof", "glc", "wav"]
        write("resolutions.csv", ["alias", "compset", "not_compset"] + names + ["mask"],
              [[e.alias, e.compset or "", e.not_compset or ""]
               + [e.grids.get(n, "") for n in names] + [e.mask or ""] for e in self.entries])
        write("dropped_resolutions.csv", ["alias", "reason"],
              [[e.alias, reason] for e, reason in self.dropped])
        write("default_grids.csv", ["grid", "compset", "value"], self.defaults)
        write("custom_grids.csv", ["component", "grid", "compset", "not_compset"],
              [[comp, name, d.compset_constr, d.not_compset_constr]
               for comp, domains in self.domains.items() for name, d in domains.items()])
        write("rejected_compsets.csv", ["alias", "reason"], self.rejected)
        (directory / "SOURCES.txt").write_text(self.header() + "\n")
