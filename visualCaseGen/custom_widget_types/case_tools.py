from pathlib import Path
import shlex
import os

from ProConPy.config_var import cvars
from visualCaseGen.case_plan import (
    run_xmlchange_command, user_nl_filenames, user_nl_lines, write_user_nl, xmlchange_command)
from visualCaseGen.custom_widget_types.dummy_output import DummyOutput


def is_ccs_config_writeable(cime):
    srcroot = cime.srcroot
    ccs_config_root = Path(srcroot) / "ccs_config"
    assert (
        ccs_config_root.exists()
    ), f"ccs_config_root {ccs_config_root} does not exist."
    modelgrid_aliases_xml = ccs_config_root / "modelgrid_aliases_nuopc.xml"
    return os.access(modelgrid_aliases_xml, os.W_OK)


def append_user_nl(
    model,
    var_val_pairs,
    do_exec,
    comment=None,
    log_title=True,
    out=None,
    *,
    caseroot=None,
    ninst=None,
):
    """Apply changes to a given user_nl file.

    Parameters
    ----------
    model : str
        The model whose user_nl file will be modified.
    var_val_pairs : list of tuples
        A list of tuples, where each tuple contains a variable name and its value.
    do_exec : bool
        If True, execute the commands. If False, only print them.
    comment : str, optional
        A comment to print before the changes.
    log_title: bool, optional
        If True, print the log title "Adding parameter changes to user_nl_filename".
    out : Output, optional
        The output widget to use for displaying log messages
    caseroot : str or Path, optional
        The case directory. Defaults to the CASEROOT config variable.
    ninst : int, optional
        The number of instances, which decides between user_nl_<model> and
        user_nl_<model>_NNNN. Defaults to the NINST config variable.
    """

    # confirm var_val_pairs is a list of tuples:
    assert isinstance(var_val_pairs, list)
    assert all(isinstance(pair, tuple) for pair in var_val_pairs)

    out = DummyOutput() if out is None else out

    caseroot = cvars["CASEROOT"].value if caseroot is None else caseroot
    ninst = cvars["NINST"].value if ninst is None else ninst

    for user_nl_filename in user_nl_filenames(model, ninst):
        # Print the changes to the user_nl file:
        with out:
            for line in user_nl_lines(user_nl_filename, var_val_pairs, comment, log_title):
                print(line)
        if do_exec:
            write_user_nl(Path(caseroot) / user_nl_filename, var_val_pairs, comment)


def xmlchange(var, val, do_exec=True, is_non_local=False, out=None, *, caseroot=None):
    """Apply custom xml changes to the case.

    Parameters
    ----------
    var : str
        The xml variable to change.
    val
        The new value. It reaches ./xmlchange as part of a single argument,
        so it is never interpreted by a shell.
    do_exec : bool
        If True, execute the commands. If False, only print them.
    is_non_local : bool
        If True, the case is being created on a machine different from the one
        that runs visualCaseGen.
    out : Output
        The output widget to use for displaying log messages.
    caseroot : str or Path, optional
        The case directory. Defaults to the CASEROOT config variable.
    """

    caseroot = cvars["CASEROOT"].value if caseroot is None else caseroot

    cmd = xmlchange_command(var, val, is_non_local)

    out = DummyOutput() if out is None else out
    with out:
        print(shlex.join(cmd))

    if not do_exec:
        return

    run_xmlchange_command(cmd, caseroot)
