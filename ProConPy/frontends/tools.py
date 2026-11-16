"""Tools, i.e., programs that a stage runs, e.g., to make files that later stages read, and
the runner that runs a tool while the frontend stays usable.

A tool has a name, a title, the names of the configuration values it reads, its actions, i.e.,
the buttons of its panel, and hooks that a subclass fills (see Tool). It holds its own state,
e.g., the values of its fields and the id of its last run, and it can add values to the
configuration that later tools read (see Tool.provides). Its run receives a copy of the
configuration, taken when the run starts.

A ToolRun runs one action of a tool in a thread. The thread never touches a frontend: it
collects the output and the result, and calls notify, which a frontend uses to schedule its
update on its own event loop (see Controller).

A tool's work that prints its progress, e.g., a library function, can run in a new process with
run_function, so that the lines it prints reach the tool's output and Cancel can stop it. A
function called in the thread would print to the frontend's own output instead.
"""

import json
import os
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import dataclass

#: The states of a run.
RUNNING, DONE, FAILED, CANCELLED = "running", "done", "failed", "cancelled"


@dataclass(frozen=True)
class ToolResult:
    """The result of a run of a tool.

    It consists of:
     - ok: True if the run did what it should.
     - message: what to tell the user, e.g., which file is missing.
     - links: (text, path) pairs for the user to open, e.g., a notebook.
     - details: the traceback of an error, for an issue report, or None.
     - open: a path for the frontend to open when the run ends, e.g., the notebook it wrote,
       or None. A frontend may not be able to, so the path is among the links too.
    """

    ok: bool
    message: str = ""
    links: tuple = ()
    details: str | None = None
    open: str | None = None


class Cancelled(Exception):
    """The user cancelled the run."""


class Tool:
    """A tool. A subclass implements run, and may override the other hooks, which have these
    defaults:
     - fields(config) and set_field(name, text): the tool's own fields, as screen Fields, and
       how text sets one. By default, none. A field may have the name of a variable of the
       spec, e.g., for the spec's constraints to check its values; while the tool's stage is
       active, set(name, text) sets the tool's field.
     - missing(action, config): the inputs that have no value. An action can run once none
       is missing.
     - available(action, config): True. False disables the action, e.g., when a file it
       needs does not exist.
     - shown(action, config): True. False leaves the action out of the panel.
     - confirmable(config): whether the stage can be confirmed: once the last run succeeded
       with the inputs that the configuration has now.
     - reset(): forget the last run, e.g., when the user starts over.
     - provides(): the values the tool adds to the configuration, for later tools. By
       default, none.
     - run(action, config, log, cancel): do the work and return a ToolResult. log(line) adds
       a line to the tool's output, and cancel is set when the user cancels the run.
    """

    def __init__(self, name, title, inputs=(), actions=(("run", "Run"),), cancellable=False,
                 confirms=()):
        """Create a tool.

        Parameters
        ----------
        name, title : str
            The name, and the title its panel shows.
        inputs : sequence of str
            The names of the configuration values it reads.
        actions : sequence of (str, str)
            The names and labels of its actions.
        cancellable : bool
            True if a run can be cancelled, e.g., a subprocess.
        confirms : sequence of str
            The actions whose successful run confirms the stage by itself, e.g., a run that
            completes the stage's work. A stage whose tool has such an action asks for no
            confirmation.
        """
        self.name, self.title = name, title
        self.inputs, self.actions = tuple(inputs), tuple(actions)
        self.cancellable = cancellable
        self.confirms = frozenset(confirms)
        #: The result of the last run, and the inputs it ran with.
        self.result, self.ran_with = None, None

    def fields(self, config):
        """Return the tool's own fields, as screen Fields."""
        return ()

    def set_field(self, name, text):
        """Set a field from text, and return None, or a message if the text is refused. A
        cell of a matrix field has a name of its own (see screen.cell_name)."""
        return f"The tool has no field {name!r}."

    def missing(self, action, config):
        """Return the names of the inputs that an action needs and that have no value."""
        return [name for name in self.inputs if config.get(name) is None]

    def available(self, action, config):
        """Return True if an action can be chosen now, e.g., a standard map exists."""
        return True

    def shown(self, action, config):
        """Return True if the panel shows an action now. An action that applies only after
        another, e.g., one that needs fields the other reveals, can be left out until then."""
        return True

    def reset(self):
        """Forget the runs, e.g., when the user starts over."""
        self.result, self.ran_with = None, None

    def provides(self):
        """Return the values the tool adds to the configuration, for later tools, by name."""
        return {}

    def run(self, action, config, log, cancel):
        """Do an action and return a ToolResult. See the class's description."""
        raise NotImplementedError

    def confirmable(self, config):
        """Return (True, "") if the stage can be confirmed, else (False, why not).

        By default: the last run succeeded with the inputs that the configuration has now and
        the values that the tool's own fields have now.
        """
        if self.result is None:
            return False, f"Run {self.title} first."
        if not self.result.ok:
            return False, f"The last run of {self.title} failed. Run it again."
        if self.ran_with != self.snapshot(config):
            return False, f"The inputs changed since {self.title} ran. Run it again."
        return True, ""

    def snapshot(self, config):
        """Return the values of the tool's inputs in a configuration and of its own fields,
        e.g., a matrix, so that a change of either asks for a new run."""
        fields = tuple((field.name, field.text, field.cells) for field in self.fields(config))
        return tuple(config.get(name) for name in self.inputs) + (fields,)


def run_subprocess(command, log, cancel, cwd=None, env=None):
    """Run a command, give each line of its output to log, and return its exit code.

    The output and the error output are read together, line by line. If cancel is set, the
    command is terminated and Cancelled is raised.

    Parameters
    ----------
    command : list of str
        The command and its arguments.
    log : callable
        Takes one line of output.
    cancel : threading.Event
        Set when the user cancels the run.
    cwd : str or Path, optional
        The working directory.
    env : dict of str to str, optional
        The environment of the command. By default, this process's.
    """
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, bufsize=1)
    reader = threading.Thread(target=_read_lines, args=(process.stdout, log), daemon=True)
    reader.start()
    while process.poll() is None:
        if cancel.is_set():
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
            reader.join(timeout=5)
            raise Cancelled()
        time.sleep(0.1)
    reader.join(timeout=5)
    return process.returncode


def _read_lines(stream, log):
    """Give each line of a stream to log, without its line end."""
    for line in stream:
        log(line.rstrip("\n"))


#: The start of the line on which the process of run_function prints the function's result.
_RESULT = "\x1eresult:"

#: The program that run_function runs: it calls the function named by its first argument, with
#: the keyword arguments of its second, in JSON, and prints the result after _RESULT.
_CALL = f"""import importlib, json, sys
module, name = sys.argv[1].split(":")
result = getattr(importlib.import_module(module), name)(**json.loads(sys.argv[2]))
print({_RESULT!r} + json.dumps(result), flush=True)
"""


class FunctionFailed(RuntimeError):
    """The function that run_function called raised an exception. The message is the last line
    of its output, e.g., "ValueError: ...", and the output has the traceback."""


def run_function(target, kwargs, log, cancel, cwd=None):
    """Call a function in a new Python process, give each line it prints to log, and return
    what it returns.

    The process runs this Python, with this process's module path, so it imports what this
    process imports. If cancel is set, the process is terminated and Cancelled is raised.

    Parameters
    ----------
    target : str
        The function, as "module:function", e.g., "package.tools:make_maps".
    kwargs : dict
        The keyword arguments, which must convert to JSON, as must the result.
    log : callable
        Takes one line of output.
    cancel : threading.Event
        Set when the user cancels the run.
    cwd : str or Path, optional
        The working directory.

    Raises
    ------
    FunctionFailed
        If the function raises, or the process ends without a result.
    """
    results, lines = [], []

    def take(line):
        if line.startswith(_RESULT):
            results.append(json.loads(line[len(_RESULT):]))
        else:
            lines.append(line)
            log(line)

    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    code = run_subprocess([sys.executable, "-u", "-c", _CALL, target, json.dumps(kwargs)],
                          take, cancel, cwd=cwd, env=env)
    if code != 0 or not results:
        last = next((line for line in reversed(lines) if line.strip()), "")
        raise FunctionFailed(last or f"{target} ended with exit code {code}.")
    return results[0]


class ToolRun:
    """One run of an action of a tool, in a thread.

    It consists of the tool, the action, its state (RUNNING, DONE, FAILED or CANCELLED), the
    lines of output so far, and the result once the run ends. A run that raises ends FAILED,
    with the error's message and traceback in its result.
    """

    def __init__(self, tool, action, config, notify=None):
        """Start a run.

        Parameters
        ----------
        tool : Tool
            The tool.
        action : str
            The name of the action.
        config : Mapping
            The configuration. The run receives a copy, taken now.
        notify : callable, optional
            Called from the thread, with no argument, when lines arrive and when the run ends.
        """
        self.tool, self.action = tool, action
        self.state, self.result = RUNNING, None
        self._lines, self._lock = [], threading.Lock()
        self._cancel = threading.Event()
        self._notify = notify
        #: The copy of the configuration that the run reads.
        self.config = dict(config)
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    @property
    def lines(self):
        """Return the lines of output so far."""
        with self._lock:
            return tuple(self._lines)

    def cancel(self):
        """Ask the run to stop. A subprocess is terminated; other runs end at their next
        check of the cancel event."""
        self._cancel.set()

    def wait(self, timeout=None):
        """Wait until the run ends, and return True if it has ended."""
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _log(self, line):
        """Add a line of output."""
        with self._lock:
            self._lines.append(str(line))
        if self._notify is not None:
            self._notify()

    def _work(self):
        """Run the action, and record its result and state."""
        try:
            result = self.tool.run(self.action, self.config, self._log, self._cancel)
            state = DONE if result.ok else FAILED
        except Cancelled:
            result, state = ToolResult(False, f"{self.tool.title} was cancelled."), CANCELLED
        except Exception as error:
            result = ToolResult(False, f"{self.tool.title} failed: {error}",
                                details=traceback.format_exc())
            state = FAILED
        self.result, self.state = result, state
        if self._notify is not None:
            self._notify()
