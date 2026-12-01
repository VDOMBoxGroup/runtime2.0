"""Take modules out of sys.modules while other threads may be importing them.

Python ends the load of a module with sys.modules.pop(name): when another thread took the module out meanwhile, the
import fails with KeyError(name). And when modules go one by one, one that is imported again in between keeps the
previous version of those that had not gone yet, without any error.

A load starts by getting the lock of its module, kept in _module_locks for as long as a thread uses it, and it gets it
under the global import lock. So while that one is held nothing starts to load; if none of the modules has a lock, none
is being loaded, and all of them go at once. It is not held while waiting for the loads under way.

Importers hold the global lock to find or drop the lock of a module, and while a finder looks for a module, but not
while the code of a module runs. The finder of the libraries may then need the lock of the memory (ScriptingFinder,
managers.memory.applications). So NEVER forget modules while holding that one: each would wait for the other, for ever.
"""
import _imp
import sys
import time

from importlib import _bootstrap

from logs import log

TIMEOUT = 10.0      # seconds to wait for the loads under way
RETRY = 0.005       # seconds between two looks


def _check():
    """What is used here is internal to Python: say so when the server starts, not when a library is first sent."""
    name = "utils.imports check"
    try:
        lock = _bootstrap._get_module_lock(name)
        right = _bootstrap._module_locks[name]() is lock
        del lock
        # the lock of a module that no thread uses any more is not kept
        left = _bootstrap._module_locks.get(name)
        right = right and (left is None or left() is None) and callable(_imp.acquire_lock) and callable(_imp.release_lock)
    except Exception as error:
        raise ImportError("utils.imports does not know the import locks of this Python (%s): %s: %s" % (
            sys.version.split()[0], type(error).__name__, error))
    if not right:
        raise ImportError("utils.imports does not know the import locks of this Python (%s)" % sys.version.split()[0])


_check()


def forget_modules(subject, names, timeout=None):
    """Take all these modules of `subject` out of sys.modules at once, when none of them is being loaded. Never called
    with the lock of the memory (see above).

    After `timeout` seconds (TIMEOUT) they go all the same: what is being loaded may then fail, and the log says it.
    Return the names that were being loaded, none when all went as it should."""
    names = tuple(dict.fromkeys(names))
    locks = _bootstrap._module_locks
    timeout = TIMEOUT if timeout is None else timeout
    end = time.monotonic() + timeout
    while True:
        last = time.monotonic() >= end
        # made before the lock is taken, and emptied after: what a module held may run code as it goes
        removed, busy = [None] * len(names), []
        _imp.acquire_lock()
        try:
            for name in names:
                found = locks.get(name)
                if found is not None and found() is not None:
                    busy.append(name)
            if last or not busy:
                for index, name in enumerate(names):
                    removed[index] = sys.modules.pop(name, None)
        finally:
            _imp.release_lock()
        del removed
        if not busy:
            return ()
        if last:
            log.warning("%s: modules forgotten while being imported, after %s seconds: %s" % (
                subject, timeout, ", ".join(busy)))
            return tuple(busy)
        time.sleep(RETRY)
