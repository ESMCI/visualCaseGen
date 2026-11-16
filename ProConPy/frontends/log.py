"""The log of one frontend, i.e., the records of named loggers while the frontend is open.

A Log attaches one handler to each of its loggers, e.g., "ProConPy", when the frontend starts,
and removes it when the frontend closes. While attached, it sets each logger's level to the
log's level if that lets more records through, and it keeps the loggers' records from the root
logger's handlers, e.g., a notebook's console, so the log is the one place they show. It can
also keep the records of other loggers, e.g., a library's warnings, at their own levels. Several
logs can hold a logger at once, e.g., of two frontends in one process, in any order: the
logger's level serves all of them, and when the last one is removed, the logger is put back as
it was before the first. It never changes the root logger, and creating a Log changes
nothing.
"""

import logging
import threading
import time
import traceback

from .screen import LogRecord

#: The names of the levels a log can show, from the most detailed.
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


class _Handler(logging.Handler):
    """The handler that gives a log its records."""

    def __init__(self, log):
        super().__init__()
        self._log = log

    def emit(self, record):
        details = None
        if record.exc_info:
            details = "".join(traceback.format_exception(*record.exc_info))
        self._log.add(record.levelname, record.getMessage(), record.name, details,
                      record.created)


def _logs_on(logger):
    """Return the logs attached to a logger, in the order they were attached."""
    return [h._log for h in logger.handlers if isinstance(h, _Handler)]


def _settle(logger, saved):
    """Set a logger's level and propagation from the logs attached to it.

    With no log, the logger gets back its level and propagation from before the first log
    (saved). With logs, it does not propagate, and its level lets through the records that the
    least severe of the logs that name it keeps, as far as its own level stopped them before.
    A logger that the logs keep only as "also" keeps its own level.
    """
    level, propagate = saved
    logs = _logs_on(logger)
    if not logs:
        logger.setLevel(level)
        logger.propagate = propagate
        return
    logger.propagate = False
    wanted = [log._level for log in logs if logger.name in log.names]
    if wanted:
        effective = level if level != logging.NOTSET else logger.parent.getEffectiveLevel()
        logger.setLevel(min(effective, *wanted))
    else:
        logger.setLevel(level)


class Log:
    """The records of named loggers, kept for one frontend."""

    def __init__(self, names=("ProConPy",), level="INFO", capacity=2000, also=()):
        """Create a log. It is attached by attach().

        Parameters
        ----------
        names : sequence of str
            The names of the loggers whose records the log keeps, with those of their
            children.
        level : str
            One of LEVELS: the least severe level the log keeps.
        capacity : int
            The number of records kept. The oldest are dropped first.
        also : sequence of str
            The names of other loggers whose records the log keeps at the loggers' own
            levels, e.g., a library's warnings.
        """
        self.names, self.capacity, self.also = tuple(names), capacity, tuple(also)
        self._records, self._lock = [], threading.Lock()
        self._handler = _Handler(self)
        self._saved = None
        self._level = logging.INFO
        self.level = level
        #: The numbers of warnings and errors since the log was last read.
        self.warnings = self.errors = 0

    @property
    def level(self):
        """Return the name of the least severe level the log keeps."""
        return logging.getLevelName(self._level)

    @level.setter
    def level(self, name):
        if name not in LEVELS:
            raise ValueError(f"The level must be one of {', '.join(LEVELS)}, not {name!r}.")
        self._level = logging.getLevelName(name)
        self._handler.setLevel(self._level)
        if self._saved is not None:
            self._lower_levels()

    def attach(self):
        """Attach the handler to the loggers. Attaching twice changes nothing."""
        if self._saved is not None:
            return
        self._saved = {}
        for name in self.names + self.also:
            logger = logging.getLogger(name)
            # A log attached before this one, e.g., of a second GUI, holds the logger's state
            # from before any log
            others = _logs_on(logger)
            self._saved[name] = (others[0]._saved[name] if others
                                 else (logger.level, logger.propagate))
            logger.addHandler(self._handler)
            _settle(logger, self._saved[name])

    def detach(self):
        """Remove the handler from the loggers. A logger that no other log holds is put back
        as it was before the first log; one that another log holds is set for that log."""
        if self._saved is None:
            return
        for name, saved in self._saved.items():
            logger = logging.getLogger(name)
            logger.removeHandler(self._handler)
            _settle(logger, saved)
        self._saved = None

    def _lower_levels(self):
        """Set the levels of the log's loggers again, e.g., after its level changed."""
        for name in self.names:
            _settle(logging.getLogger(name), self._saved[name])

    def add(self, level, message, logger="", details=None, created=None):
        """Add a record, e.g., from the frontend itself.

        Parameters
        ----------
        level : str
            The level's name, e.g., "WARNING".
        message : str
            The message.
        logger : str
            The name of the logger, or "" for the frontend.
        details : str, optional
            Details, e.g., a traceback.
        created : float, optional
            The time, in seconds since the epoch. By default, now.
        """
        if logging.getLevelName(level) < self._level:
            return
        stamp = time.strftime("%H:%M:%S", time.localtime(created or time.time()))
        with self._lock:
            self._records.append(LogRecord(stamp, level, logger, message, details))
            del self._records[:-self.capacity]
            if level == "WARNING":
                self.warnings += 1
            elif level in ("ERROR", "CRITICAL"):
                self.errors += 1

    @property
    def records(self):
        """Return the records, oldest first."""
        with self._lock:
            return tuple(self._records)

    def mark_read(self):
        """Reset the numbers of warnings and errors, e.g., when the user opens the log."""
        with self._lock:
            self.warnings = self.errors = 0

    def text(self):
        """Return the records as plain text, e.g., for an issue report (see as_text)."""
        return as_text(self.records)


def as_text(records):
    """Return log records as plain text: a line per record, with its details, e.g., a
    traceback, below it."""
    lines = []
    for record in records:
        lines.append(f"{record.time} {record.level} {record.logger}: {record.message}")
        if record.details:
            lines.append(record.details.rstrip("\n"))
    return "\n".join(lines)
