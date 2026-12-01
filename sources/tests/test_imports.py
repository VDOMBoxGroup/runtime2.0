"""The libraries of an application leave sys.modules while other threads import them (utils/imports.py,
memory/application): no import fails, and no library keeps the previous version of another one.

The finder is the real one. The application and its libraries are stand-ins, run as Executable.execute runs them:
their package is imported first."""
import _imp
import importlib
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

import managers  # noqa: F401  (first, as the server does)
from utils import imports

# the commands of the server import the memory, which imports them when the server did not start before
actions = sys.modules.get("actions")
sys.modules["actions"] = ModuleType("actions")
try:
    from memory.application import application as application_module
    from memory.application import applications as applications_module
    from memory.application import libraries as libraries_module
    from memory.application import library as library_module
    from memory.application.application import MemoryApplication
    from memory.application.applications import MemoryApplications
    from memory.application.libraries import MemoryLibraries
    from memory.application.library import MemoryLibrary
finally:
    del sys.modules["actions"]
    if actions is not None:
        sys.modules["actions"] = actions

APP = "11111111-2222-3333-4444-555555555555"
WAIT = 5.0          # seconds before a thread that should have gone on is said to be stuck

# the package of the finder alone: to import startup starts the server
package = ModuleType("test_importers")
package.__path__ = [str(Path(imports.__file__).resolve().parent.parent / "startup" / "importers")]
sys.modules["test_importers"] = package
finder = importlib.import_module("test_importers.finder")


class Library(object):
    package = APP

    def __init__(self, name, source):
        self.name, self.source, self.signature = name, source, "<library %s>" % name
        self.started, self.go_on = threading.Event(), threading.Event()
        self.slow = False
        self.needs = None       # a lock taken while it is being imported

    def execute(self, context, namespace):
        __import__(self.package)
        namespace["__package__"] = self.package
        if self.slow:
            self.slow = False
            self.started.set()
            assert self.go_on.wait(WAIT)
        if self.needs is not None:
            assert self.needs.acquire(timeout=WAIT), "the lock it needs was never given back"
            self.needs.release()
        exec(compile(self.source, self.signature, "exec"), namespace)

    def get_module_names(self):
        return "%s.%s" % (APP, self.name), self.name


class Thread(threading.Thread):
    """A thread that keeps what its function returned, or the error."""

    def __init__(self, function, *arguments):
        super(Thread, self).__init__(daemon=True)
        self.function, self.arguments, self.result, self.error = function, arguments, None, None
        self.start()

    def run(self):
        try:
            self.result = self.function(*self.arguments)
        except BaseException as error:
            self.error = error

    def end(self):
        self.join(WAIT + 2)
        assert not self.is_alive(), "a thread is stuck"
        return self


@pytest.fixture
def libraries(monkeypatch):
    held = {name: Library(name, source) for name, source in (
        ("test_lib_low", "value = object()\n"),
        ("test_lib_top", "import test_lib_low\nlow = test_lib_low\n"))}
    application = SimpleNamespace(id=APP, libraries=held)
    monkeypatch.setattr(finder, "managers", SimpleNamespace(engine=SimpleNamespace(application=application)))
    found = finder.ActualScriptingFinder()
    found._scripting_modules = {}
    monkeypatch.setattr(sys, "meta_path", sys.meta_path + [found])
    yield held
    for name in list(sys.modules):
        if name.startswith(("test_lib_", APP)):
            del sys.modules[name]


@pytest.fixture(autouse=True)
def said(monkeypatch):
    """What is written in the log."""
    held = []
    monkeypatch.setattr(imports, "log", SimpleNamespace(warning=held.append))
    return held


def names(libraries):
    # the one that imports the other goes first: the order that keeps an old version when they go one by one
    return [name for key in ("test_lib_top", "test_lib_low") for name in libraries[key].get_module_names()]


def importing(library):
    """A thread stopped in the middle of the import of this library."""
    library.slow = True
    thread = Thread(importlib.import_module, library.name)
    assert library.started.wait(WAIT)
    return thread


# ---------------------------------------------------------------- what it prevents

def test_a_module_taken_out_while_it_is_imported_fails_its_import(libraries):
    thread = importing(libraries["test_lib_low"])
    sys.modules.pop("test_lib_low")
    libraries["test_lib_low"].go_on.set()
    assert isinstance(thread.end().error, KeyError) and thread.error.args == ("test_lib_low",)


# ---------------------------------------------------------------- forget_modules

def test_all_go_and_are_imported_again(libraries):
    top = importlib.import_module("test_lib_top")
    assert imports.forget_modules("test", names(libraries)) == ()
    assert not set(names(libraries)) & set(sys.modules)
    again = importlib.import_module("test_lib_top")
    assert again is not top and again.low is not top.low and again.low is sys.modules["test_lib_low"]


@pytest.mark.parametrize("name", ["test_lib_low", "test_lib_top"])
def test_an_import_under_way_is_waited_for(libraries, name):
    thread = importing(libraries[name])
    forget = Thread(imports.forget_modules, "test", names(libraries), WAIT)
    time.sleep(0.1)
    assert forget.is_alive() and name in sys.modules
    libraries[name].go_on.set()
    assert thread.end().error is None
    assert forget.end().result == () and not set(names(libraries)) & set(sys.modules)


def test_an_import_not_in_sys_modules_yet_is_waited_for(libraries, monkeypatch):
    """It was found and its module is being made: its lock is taken, and sys.modules says nothing of it."""
    started, go_on = threading.Event(), threading.Event()

    def create_module(loader, spec):
        started.set()
        assert go_on.wait(WAIT)

    monkeypatch.setattr(finder.ScriptingModuleLoader, "create_module", create_module)
    thread = Thread(importlib.import_module, "test_lib_low")
    assert started.wait(WAIT) and "test_lib_low" not in sys.modules
    forget = Thread(imports.forget_modules, "test", names(libraries), WAIT)
    time.sleep(0.1)
    assert forget.is_alive()
    go_on.set()
    assert thread.end().error is None
    assert forget.end().result == () and "test_lib_low" not in sys.modules


def test_none_keeps_an_old_version_of_another(libraries, monkeypatch):
    """Right after the one that imports the other is taken out, a thread asks for it again."""
    importlib.import_module("test_lib_top")
    threads = []

    class Modules(object):
        @staticmethod
        def pop(name, default=None):
            found = sys.modules.pop(name, default)
            if name == "test_lib_top":
                threads.append(Thread(importlib.import_module, name))
                threads[0].join(0.3)
            return found

    with monkeypatch.context() as patch:
        patch.setattr(imports, "sys", SimpleNamespace(modules=Modules))
        assert imports.forget_modules("test", names(libraries)) == ()
    top = threads[0].end().result
    assert threads[0].error is None
    assert top.low is importlib.import_module("test_lib_low")


def test_after_the_timeout_all_go_and_the_log_says_it(libraries, monkeypatch, said):
    importlib.import_module("test_lib_low")
    thread = importing(libraries["test_lib_top"])
    monkeypatch.setattr(imports, "TIMEOUT", 0.2)
    start = time.monotonic()
    assert imports.forget_modules("test", names(libraries)) == ("test_lib_top",)
    assert 0.2 <= time.monotonic() - start < 2
    assert len(said) == 1 and said[0].endswith(": test_lib_top")
    assert not set(names(libraries)) & set(sys.modules)
    libraries["test_lib_top"].go_on.set()
    assert isinstance(thread.end().error, KeyError)


def test_two_threads_import_while_all_go_fifty_times(libraries):
    stop, wrong, count = threading.Event(), [], [0, 0]

    def loop(index):
        while not stop.is_set():
            try:
                importlib.import_module("test_lib_top").low.value
                count[index] += 1
            except Exception as error:
                wrong.append(error)

    threads = [Thread(loop, index) for index in range(2)]
    try:
        for _ in range(50):
            assert imports.forget_modules("test", names(libraries), WAIT) == ()
            time.sleep(0.002)
    finally:
        stop.set()
    for thread in threads:
        assert thread.end().error is None
    assert wrong == [] and min(count) > 0
    assert importlib.import_module("test_lib_top").low is importlib.import_module("test_lib_low")


def test_what_a_module_held_goes_once_the_lock_is_given_back(libraries):
    held = []

    class Held(object):
        def __del__(self):
            held.append(_imp.lock_held())

    importlib.import_module("test_lib_low").value = Held()
    assert imports.forget_modules("test", names(libraries)) == ()
    assert held == [False]


# ---------------------------------------------------------------- what it relies on

def test_a_slow_import_of_any_module_does_not_hold_the_global_lock(tmp_path, monkeypatch, libraries):
    (tmp_path / "test_lib_plain.py").write_text(
        "import sys\nsys.test_lib_started.set()\nassert sys.test_lib_go_on.wait(5)\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    started, go_on = threading.Event(), threading.Event()
    monkeypatch.setattr(sys, "test_lib_started", started, raising=False)
    monkeypatch.setattr(sys, "test_lib_go_on", go_on, raising=False)
    importlib.import_module("test_lib_low")
    plain = Thread(importlib.import_module, "test_lib_plain")
    assert started.wait(WAIT)
    forget = Thread(imports.forget_modules, "test", names(libraries))
    forget.join(2)
    alive = forget.is_alive()
    go_on.set()
    assert plain.end().error is None and not alive
    assert forget.end().result == () and "test_lib_low" not in sys.modules


def test_nothing_starts_to_load_under_the_global_lock(libraries):
    _imp.acquire_lock()
    try:
        thread = Thread(importlib.import_module, "test_lib_low")
        thread.join(0.3)
        assert thread.is_alive() and "test_lib_low" not in sys.modules
    finally:
        _imp.release_lock()
    assert thread.end().error is None


@pytest.mark.parametrize("name, value", [("_module_locks", None), ("_module_locks", {}), ("_get_module_lock", None)])
def test_other_import_locks_are_said_when_the_server_starts(monkeypatch, name, value):
    # what utils/imports.py does when it is loaded, with a _bootstrap of its own: imports go on with the real one
    real = imports._bootstrap
    other = SimpleNamespace(_get_module_lock=real._get_module_lock, _module_locks=real._module_locks)
    setattr(other, name, value)
    with open(imports.__file__, encoding="utf-8") as source:
        text = source.read()
    assert text.count("from importlib import _bootstrap\n") == 1 and "\n_check()\n" in text
    text = text.replace("from importlib import _bootstrap\n", "")
    exec(compile(text, imports.__file__, "exec"), {"_bootstrap": real})
    with pytest.raises(ImportError, match="does not know the import locks of this Python"):
        exec(compile(text, imports.__file__, "exec"), {"_bootstrap": other})


# ---------------------------------------------------------------- the memory

BOTH = sorted(name for key in ("test_lib_low", "test_lib_top") for name in (key, "%s.%s" % (APP, key)))
LOW = [name for name in BOTH if name.endswith("low")]
TOP = [name for name in BOTH if name.endswith("top")]


class Memory(object):
    """The lock of the memory, an application with real libraries, and what is forgotten: was the lock held?"""

    def __init__(self, monkeypatch):
        self.lock, self.id, self.application, self.asked = threading.RLock(), APP, self, []
        self.real = imports.forget_modules
        monkeypatch.setattr(MemoryLibrary, "locate", lambda library, entity: None)
        for module in (application_module, applications_module, libraries_module, library_module):
            monkeypatch.setattr(module, "forget_modules", self.forget)
        self._libraries = MemoryLibraries(self)
        for name in ("test_lib_top", "test_lib_low"):
            library = object.__new__(MemoryLibrary)
            library._collection, library._name = self._libraries, name
            library.__dict__["subsystem"] = SimpleNamespace(cleanup=lambda executable: None)
            self._libraries._items[name] = library

    def autosave(self):
        pass

    def forget(self, subject, names, timeout=None):
        self.asked.append((sorted(names), self.lock._is_owned()))
        return self.real(subject, names, timeout)

    def get_module_names(self):
        return MemoryApplication.get_module_names(self)


def test_unimport_libraries_forgets_all_at_once_without_the_lock(monkeypatch):
    memory = Memory(monkeypatch)
    MemoryApplication.unimport_libraries(memory)
    assert memory.asked == [(BOTH, False)]


def test_unimport_libraries_lets_an_import_take_the_lock(libraries, monkeypatch, said):
    memory = Memory(monkeypatch)
    low = libraries["test_lib_low"]
    low.needs = memory.lock
    thread = importing(low)
    unimport = Thread(MemoryApplication.unimport_libraries, memory)
    time.sleep(0.1)
    assert unimport.is_alive()
    start = time.monotonic()
    low.go_on.set()
    assert thread.end().error is None and unimport.end().error is None
    assert time.monotonic() - start < 2 and said == [] and "test_lib_low" not in sys.modules


def test_a_renamed_library_is_forgotten_without_the_lock(monkeypatch):
    memory = Memory(monkeypatch)
    library = memory._libraries["test_lib_low"]
    library._set_name("test_lib_other")
    assert memory.asked == [(LOW, False)] and memory._libraries["test_lib_other"] is library


def test_a_deleted_library_is_forgotten_without_the_lock(monkeypatch):
    memory = Memory(monkeypatch)
    del memory._libraries["test_lib_top"]
    assert memory.asked == [(TOP, False)] and "test_lib_top" not in memory._libraries


def test_unload_forgets_without_the_lock(monkeypatch):
    memory = Memory(monkeypatch)
    engine = SimpleNamespace(threads=SimpleNamespace(stop=lambda uuid: None))
    monkeypatch.setattr(applications_module, "managers", SimpleNamespace(engine=engine))
    monkeypatch.setattr(applications_module, "MemoryApplicationGhost", type("Ghost", (object,), {}))
    MemoryApplications.unload(SimpleNamespace(_lock=memory.lock, _items={APP: memory}, _queue=None), APP)
    assert memory.asked == [(BOTH, False)]


def test_a_new_source_never_waits_for_a_finder_that_needs_the_lock(libraries, monkeypatch):
    """A finder looks for a module under the global import lock, and needs the lock of the memory."""
    memory = Memory(monkeypatch)
    started, got = threading.Event(), []

    class Finder(object):
        @staticmethod
        def find_spec(name, path=None, target=None):
            if name == "test_lib_low":
                started.set()
                got.append(memory.lock.acquire(timeout=WAIT))
                if got[0]:
                    memory.lock.release()

    monkeypatch.setattr(sys, "meta_path", [Finder] + sys.meta_path)
    with memory.lock:
        thread = Thread(importlib.import_module, "test_lib_low")
        assert started.wait(WAIT)
        memory._libraries["test_lib_low"].source_code = "value = 1"
    assert thread.end().error is None and got == [True]
    assert memory.asked == []
