
"""Colours of the console log.

The console shows the same lines the log file keeps; here they are painted so
that the eye finds at once what matters: an error, a slow answer, the action
that was run, and what belongs to the same request (one colour per thread).
What only repeats itself (import lookups, the announcement of a web service
call, identifiers) is dimmed. The text itself is never changed, only wrapped
in ANSI sequences, and only when the console is a terminal that shows them.
"""

import os
import re
import sys

from . import levels


RESET = "\x1b[0m"


def _sgr(*codes):
    return "\x1b[%sm" % ";".join(str(code) for code in codes)


def _tone(number, bold=False):
    return _sgr(1, 38, 5, number) if bold else _sgr(38, 5, number)


DIM = _tone(240)
FAINT = _tone(244)
PLAIN = _tone(250)
BRIGHT = _tone(255, bold=True)
DATE = _tone(238)
TIME = _tone(246)
GOOD = _tone(78)
FAIR = _tone(221)
BAD = _tone(203, bold=True)
ERROR = _tone(203)
ERROR_HEAD = _tone(196, bold=True)
ERROR_OWN = _tone(216, bold=True)   # a line of a trace that is in an application, not in the server
ERROR_DIM = _tone(131)
WARNING = _tone(221)
WARNING_HEAD = _tone(220, bold=True)
DEBUG = _tone(244)
ACTION = _tone(81, bold=True)
OBJECT = _tone(252, bold=True)
METHOD = _tone(117, bold=True)

# One colour per thread: the lines of one request are read together.
THREADS = tuple(_tone(number) for number in (67, 108, 139, 173, 73, 144, 175, 110, 102, 180, 66, 146))
NAMED_THREAD = _tone(245)

# The modules that write most have their colour; the others take one from their name.
MODULES = {
    "web": _tone(75), "soap": _tone(69), "engine": _tone(176), "module": _tone(80), "memory": _tone(72),
    "scripting": _tone(179), "startup": _tone(242), "server": _tone(250), "storage": _tone(72),
    "security": _tone(209), "session": _tone(109), "scheduler": _tone(143), "watcher": _tone(103),
    "resource": _tone(108), "database": _tone(114), "mailing": _tone(174), "logs": _tone(245)}
OTHER_MODULES = tuple(_tone(number) for number in (74, 107, 140, 172, 37, 133, 98, 137))

CAPTION = re.compile(r"(\d{4}-\d\d-\d\d )(\d\d:\d\d:\d\d)( +)")
THREAD_WIDTH = 22
HEAD = re.compile(r"(?:\[([^\]]+)\]( +))?(DEBUG: |WARNING: |ERROR: )?")
NUMBER = re.compile(r"\d+")
GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

SOAP_CALL = re.compile(r"(Soap method call: )(\w+)(, respsize: )(\d+)(, ?resptime: ?)([\d.eE+-]+)(.*)")
EXECUTE = re.compile(r"(Execute(?: and render)? action )(%s)(:)(.*?)( of (?:object|application) )(%s)(:)(.*)"
                     % (GUID.pattern, GUID.pattern))
WEBDAV = re.compile(r"(WebDAV )([A-Z]+)( )(.*?)( -> )(\d{3})(.*?)(\d+)( ms)(.*)")
HTTP_REQUEST = re.compile(r"(Http request to )(\S+)(.*)")
QUIET = re.compile(r"Importer lookup>>> |Web service request from |Container id: ")
IMPORT = re.compile(r"(Importer lookup>>> )(\S+)(.*)")
TRACE_OWN = re.compile(r"\s+<(?:applications|python |vscript )")
TRACE_SERVER = re.compile(r"(\s+)(\S+:\d+:\S+)( \.{3,} | )(.*)")
EXCEPTION = re.compile(r"\s*(?:Traceback \(most recent call last\)|[A-Za-z_][\w.]*(?:Error|Exception|Fault)\b)")

SLOW_SECONDS = 1.0     # an answer that took this long is shown as bad
FAIR_SECONDS = 0.1     # and this long as worth a look
LARGE_BYTES = 1 << 20


def _enable_windows_terminal(stream):
    """Asks a Windows console to interpret ANSI sequences; says whether it will."""
    try:
        import ctypes
        import msvcrt
        kernel = ctypes.windll.kernel32
        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)):
            return False
        if mode.value & 0x0004:  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
            return True
        return bool(kernel.SetConsoleMode(ctypes.c_void_p(handle), mode.value | 0x0004))
    except Exception:
        return False


def supported(stream):
    """Whether what is written to the stream may carry colours."""
    if os.environ.get("NO_COLOR"):
        return False
    try:
        if not stream.isatty():
            return False
    except Exception:
        return False
    if sys.platform == "win32":
        return _enable_windows_terminal(stream)
    return os.environ.get("TERM", "") != "dumb"


def _duration(seconds):
    return BAD if seconds >= SLOW_SECONDS else FAIR if seconds >= FAIR_SECONDS else GOOD


def _thread(name):
    found = NUMBER.search(name)
    if found is None or not name.startswith("Thread"):
        return NAMED_THREAD
    return THREADS[int(found.group(0)) % len(THREADS)]


def _module(name):
    key = name.strip().lower()
    if key in MODULES:
        return MODULES[key]
    if GUID.fullmatch(key):   # what an application printed: its identifier says nothing to the eye
        return DIM
    return OTHER_MODULES[sum(ord(char) for char in key) % len(OTHER_MODULES)]


def _dim_guids(text, colour):
    return GUID.sub(lambda found: DIM + found.group(0) + colour, text)


def _message(text):
    found = SOAP_CALL.fullmatch(text)
    if found:
        label, name, size_label, size, time_label, taken, rest = found.groups()
        try:
            seconds = float(taken)
        except ValueError:
            seconds = 0.0
        return "".join((FAINT, label, METHOD, name, FAINT, size_label,
                        FAIR if int(size) >= LARGE_BYTES else PLAIN, size, FAINT, time_label,
                        _duration(seconds), taken, FAINT, rest))
    found = EXECUTE.fullmatch(text)
    if found:
        verb, action_id, colon, action, link, owner_id, colon2, owner = found.groups()
        return "".join((PLAIN, verb, DIM, action_id, colon, ACTION, action, PLAIN, link,
                        DIM, owner_id, colon2, OBJECT, owner))
    found = WEBDAV.fullmatch(text)
    if found:
        label, method, space, path, arrow, status, middle, taken, unit, rest = found.groups()
        status_colour = GOOD if status[0] == "2" else FAINT if status[0] == "3" else FAIR if status[0] == "4" else BAD
        return "".join((FAINT, label, METHOD, method, space, PLAIN, path, FAINT, arrow, status_colour, status,
                        FAINT, middle, _duration(int(taken) / 1000.0), taken, unit, FAINT, rest))
    found = IMPORT.fullmatch(text)
    if found:
        return "".join((DIM, found.group(1), FAINT, found.group(2), DIM, found.group(3)))
    if QUIET.match(text):
        return DIM + text
    found = HTTP_REQUEST.fullmatch(text)
    if found:
        return "".join((FAINT, found.group(1), BRIGHT, found.group(2), FAINT, found.group(3)))
    if EXCEPTION.match(text) or text.lstrip().startswith('File "'):
        return ERROR + text   # a trace an application printed by itself
    return PLAIN + _dim_guids(text, PLAIN)


def _error(text):
    if TRACE_OWN.match(text):
        return ERROR_OWN + _dim_guids(text, ERROR_OWN)
    found = TRACE_SERVER.fullmatch(text)
    if found and text.startswith("    "):
        indent, place, dots, code = found.groups()
        return "".join((indent, ERROR, place, ERROR_DIM, dots, ERROR, _dim_guids(code, ERROR)))
    if text.startswith("    ") and not EXCEPTION.match(text):
        return ERROR + _dim_guids(text, ERROR)
    return ERROR_HEAD + _dim_guids(text, ERROR_HEAD)


def _line(line, level):
    parts = []
    found = CAPTION.match(line)
    if found:
        date, time, gap = found.groups()
        thread = line[found.end():found.end() + THREAD_WIDTH]
        line = line[found.end() + THREAD_WIDTH:]
        parts.extend((DATE, date, TIME, time, gap, _thread(thread), thread))
    found = HEAD.match(line)
    module, gap, prefix = found.groups()
    text = line[found.end():]
    if prefix is not None:
        level = levels.PREFIXES.index(prefix)
    if module is not None:
        parts.extend((_module(module), "[", module, "]", gap))
    if level == levels.ERROR:
        if prefix:
            parts.extend((ERROR_HEAD, prefix))
        parts.append(_error(text))
    elif level == levels.WARNING:
        if prefix:
            parts.extend((WARNING_HEAD, prefix))
        parts.append(WARNING + _dim_guids(text, WARNING))
    elif level == levels.DEBUG:
        parts.append(DEBUG + (prefix or "") + _dim_guids(text, DEBUG))
    else:
        parts.append(_message(text))
    parts.append(RESET)
    return "".join(parts)


def paint(text, level=levels.MESSAGE):
    """The text of one console write, each of its lines painted; line ends are kept as they are."""
    pieces = []
    for line in text.splitlines(True):
        body = line.rstrip("\r\n")
        pieces.append((_line(body, level) if body.strip() else body) + line[len(body):])
    return "".join(pieces)
