"""Sessions, run in-process: the real VDOM_request and session manager, a
handler that only carries what the request reads, and no socket.

What is checked: a web request is in the session its cookie names and in no
other; an e2vdom event cannot move a page into another session; a SOAP call
names a SOAP session only, with its key; a sign-in gives a new session id.
"""
import builtins
import json
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import quote

import pytest

import managers
import settings
from session import manager as session_module
from session.manager import VDOM_session_manager


if not hasattr(builtins, "VDOM_CONFIG"):
    builtins.VDOM_CONFIG = {}
for key, value in (("SESSION-LIFETIME", 1200), ("SOAP-POST-URL", "/SOAP"), ("TEMP-DIRECTORY", ".")):
    builtins.VDOM_CONFIG.setdefault(key, value)

APPLICATION = "11111111-2222-3333-4444-555555555555"


class Handler(object):
    """What VDOM_request reads of the HTTP handler."""

    def __init__(self, path, method="get", body=b""):
        self.command = method.upper()
        self.path = path
        self.client_address = ("127.0.0.1", 50000)
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.server = SimpleNamespace(
            server_address=("127.0.0.1", 8084),
            virtual_hosting=lambda: SimpleNamespace(get_site=lambda name: None, get_def_site=lambda: None))

    def body_fully_read(self):
        pass


@pytest.fixture
def sessions(monkeypatch):
    """The real manager, without its cleaning thread."""
    monkeypatch.setattr(session_module, "VDOM_session_cleaner",
                        lambda manager: SimpleNamespace(start=lambda: None))
    manager = VDOM_session_manager()
    monkeypatch.setattr(managers, "session_manager", manager, raising=False)
    requests = SimpleNamespace(current=None)
    requests.get_request = lambda: requests.current
    monkeypatch.setattr(managers, "request_manager", requests, raising=False)
    return manager


def web_request(path="/home", cookie=None, method="get", body=b"", content_type=None):
    from request.request import VDOM_request
    headers = {"host": "localhost:8084"}
    if cookie is not None:
        headers["cookie"] = cookie
    if body:
        headers["content-length"] = str(len(body))
        headers["content-type"] = content_type or "application/x-www-form-urlencoded"
    request = VDOM_request({"headers": headers, "handler": Handler(path, method, body), "method": method})
    managers.request_manager.current = request
    return request


def response_sid(request):
    cookies = request.response_cookies()
    return cookies["sid"].value if "sid" in cookies else None


# ---------------------------------------------------------------- a page uses its cookie only

def test_sid_in_the_query_is_ignored(sessions):
    other = sessions.create_session()
    mine = sessions.create_session()
    request = web_request("/home?sid=%s" % other, cookie="sid=%s" % mine)
    assert request.session().id() == mine and request.sid == mine
    assert request.arguments().arguments()["sid"] == mine
    assert response_sid(request) == mine


def test_sid_in_the_query_without_cookie_gives_a_new_session(sessions):
    other = sessions.create_session()
    request = web_request("/home?sid=%s" % other)
    assert request.session().id() != other
    assert response_sid(request) == request.session().id()
    assert sessions[other] is not None  # nothing removed


def test_sid_in_a_form_or_json_body_is_ignored(sessions):
    other = sessions.create_session()
    form = web_request("/home", method="post", body=("sid=%s&a=1" % other).encode())
    assert form.session().id() != other
    posted = web_request("/home", method="post", body=json.dumps({"sid": other}).encode(),
                         content_type="application/json")
    assert posted.session().id() != other


def test_several_sid_cookies(sessions):
    mine = sessions.create_session()
    # a dead one and a live one: the live one
    request = web_request(cookie="sid=dead0000; sid=%s" % mine)
    assert request.session().id() == mine and response_sid(request) == mine
    # two live ones: neither, and no cookie that would replace the visitor's
    other = sessions.create_session()
    request = web_request(cookie="sid=%s; sid=%s" % (other, mine))
    assert request.session().id() not in (mine, other)
    assert response_sid(request) is None
    assert sessions[mine] is not None and sessions[other] is not None
    # the same one twice is one
    request = web_request(cookie="sid=%s; sid=%s" % (mine, mine))
    assert request.session().id() == mine


# ---------------------------------------------------------------- e2vdom: the events name the cookie's session

def datafield(sid, application=APPLICATION):
    return ("<EVENTS><APPLICATION ID='%s'/><SESSION ID='%s'/>"
            "<EVENT objSrcID='o_aaaa' name='click'></EVENT><STATE value='0' /></EVENTS>"
            % (application, sid))


@pytest.fixture
def host(monkeypatch, sessions):
    """An application whose events reach nothing, and a BlueMail transport
    that says what it received."""
    from admin import bluedynamic
    received = []
    application = SimpleNamespace(id=APPLICATION, objects=SimpleNamespace(catalog={}),
                                  events=SimpleNamespace(catalog={}))
    monkeypatch.setattr(managers, "memory", SimpleNamespace(applications={APPLICATION: application}), raising=False)
    monkeypatch.setattr(bluedynamic, "events", lambda request, ev, scope: received.append(scope) or {})
    return SimpleNamespace(application=application, received=received)


def send_event(cookie, sid, application=APPLICATION):
    from admin import e2vdom
    request = web_request("/e2vdom.py", cookie=cookie, method="post",
                          body=("datafield=" + quote(datafield(sid, application))).encode())
    e2vdom.run(request)
    return request, request.output()


def test_event_of_the_cookie_session_runs(host):
    mine = managers.session_manager.create_session()
    request, answer = send_event("sid=%s" % mine, mine)
    assert b"SESSIONISOVER" not in answer and b"<STATE" in answer
    assert request.session().id() == mine


def test_event_naming_another_session_is_refused(host):
    sessions = managers.session_manager
    mine, other = sessions.create_session(), sessions.create_session()
    sessions[other]["current_user"] = "someone"
    request, answer = send_event("sid=%s" % mine, other)
    assert b"SESSIONISOVER" in answer and b"<STATE" not in answer
    assert request.session().id() == mine
    # nothing removed, nothing changed
    assert sessions[mine] is not None and sessions[other]["current_user"] == "someone"
    assert response_sid(request) == mine


def bluemail_session(application=APPLICATION):
    sessions = managers.session_manager
    sid = sessions.create_session()
    sessions[sid].bd_scope = {"application": application, "inactivite": 600, "fin": 4102444800}
    return sid


def test_bluemail_event_within_its_scope(host):
    bd = bluemail_session()
    visitor = managers.session_manager.create_session()
    managers.session_manager[visitor]["current_user"] = "visitor"
    request, answer = send_event("sid=%s" % visitor, bd)
    assert b"SESSIONISOVER" not in answer and b"<STATE" in answer
    assert request.session().id() == bd and host.received[-1]["application"] == APPLICATION
    # the visitor's own session stays, and its cookie is not replaced
    assert managers.session_manager[visitor]["current_user"] == "visitor"
    assert response_sid(request) is None


def test_bluemail_event_without_cookie(host):
    bd = bluemail_session()
    request, answer = send_event(None, bd)
    assert b"<STATE" in answer and request.session().id() == bd and response_sid(request) is None


def test_bluemail_event_out_of_its_scope(host):
    bd = bluemail_session()
    request, answer = send_event(None, bd, application="99999999-2222-3333-4444-555555555555")
    assert b"SESSIONISOVER" in answer and not host.received


# ---------------------------------------------------------------- SOAP: its own sessions, with their key

@pytest.fixture
def soap(monkeypatch, sessions):
    """soap/server.py, with the parts of the server it imports and these
    tests do not reach left out; a user `admin` whose password is `secret`."""
    import hashlib
    import sys
    from unittest import mock
    for name in ("security", "file_access", "logs", "logs.levels", "memory", "database", "database.dbobject"):
        if name not in sys.modules:
            monkeypatch.setitem(sys.modules, name, mock.MagicMock())
    for name in [name for name in sys.modules if name == "soap" or name.startswith("soap.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(builtins, "_", lambda text: text, raising=False)
    import soap.server as server
    from soap import soaputils
    password = hashlib.md5(b"secret").hexdigest()
    monkeypatch.setattr(managers, "user_manager", SimpleNamespace(
        match_user_md5=lambda login, md5: login == "admin" and md5 == password), raising=False)
    service = server.VDOM_web_services_server()

    def open_session():
        managers.request_manager.current = web_request("/SOAP", method="post", body=b"<x/>", content_type="text/xml")
        answer = service.open_session("admin", password)
        found = {name: answer.split("<%s><![CDATA[" % name)[1].split("]]>")[0]
                 for name in ("SessionId", "SessionKey", "HashString")}
        protector = soaputils.VDOM_session_protector(found["HashString"])
        return found["SessionId"], protector, protector.next_session_key(found["SessionKey"])

    return SimpleNamespace(server=server, service=service, open_session=open_session,
                           check=service._VDOM_web_services_server__check_session)


def soap_call(sid):
    """A SOAP request: no cookie, its session in its arguments."""
    request = web_request("/SOAP", method="post", body=b"<x/>", content_type="text/xml")
    return request, request.use_soap_session(sid)


def test_soap_session_and_key_still_work(soap):
    sid, protector, key = soap.open_session()
    request, taken = soap_call(sid)
    assert taken and request.session().id() == sid and request.session().user == "admin"
    assert soap.check(sid, "%s_0" % key) is True
    key = protector.next_session_key(key)
    request, taken = soap_call(sid)
    assert taken and soap.check(sid, "%s_1" % key) is True
    # a wrong key still closes the SOAP session, as before
    assert soap.check(sid, "0000000000_2") is False and managers.session_manager[sid] is None


def test_soap_names_no_web_session(soap):
    web = managers.session_manager.create_session()
    managers.session_manager[web]["current_user"] = "someone"
    request, taken = soap_call(web)
    assert not taken and request.session().id() != web
    with pytest.raises(Exception):
        soap.check(web, "0000000000_0")
    with pytest.raises(Exception):
        soap.service.close_session(web)
    # the web session is neither taken nor closed
    assert managers.session_manager[web]["current_user"] == "someone"


def test_soap_names_no_bluemail_session(soap):
    bd = bluemail_session()
    request, taken = soap_call(bd)
    assert not taken and managers.session_manager[bd] is not None


# ---------------------------------------------------------------- an id just replaced does not replace the new cookie

def test_late_request_with_a_replaced_id_sets_no_cookie(sessions):
    old = sessions.create_session()
    sessions.replace(old)
    late = web_request(cookie="sid=%s" % old)
    assert late.session().id() != old and response_sid(late) is None
    assert sessions[old] is None
    # an id never seen is a new visitor: it gets its cookie
    unknown = web_request(cookie="sid=0123456789abcdef")
    assert response_sid(unknown) == unknown.session().id()


def test_replaced_ids_are_forgotten(sessions, monkeypatch):
    monkeypatch.setattr(settings, "SESSION_REPLACED_MAX", 3)
    olds = [sessions.create_session() for _ in range(5)]
    for sid in olds:
        sessions.replace(sid)
    assert [sessions.replaced(sid) for sid in olds] == [False, False, True, True, True]
    monkeypatch.setattr(settings, "SESSION_REPLACED_DELAY", -1)
    assert not sessions.replaced(olds[-1])


# ---------------------------------------------------------------- a sign-in gives a new id

def sign_in(request, user="marie"):
    """What erm_proadmin.login does once the password is checked."""
    request.renew_session(keep=("lang",), values={"current_user": user})


def test_a_fixed_id_does_not_survive_sign_in(sessions):
    # an id obtained before the sign-in - set in the visitor's browser by somebody else
    fixed = web_request().session().id()
    sessions[fixed]["lang"] = "fr"
    sessions[fixed]["company"] = "chosen before"
    request = web_request("/login", cookie="sid=%s" % fixed)
    old_object = request.session()
    sign_in(request)
    new = request.session()
    assert new.id() != fixed and request.sid == new.id() and response_sid(request) == new.id()
    assert request.arguments().arguments()["sid"] == new.id()
    # a closed list is kept, the rest is not
    assert new["current_user"] == "marie" and new["lang"] == "fr" and new["company"] is None
    # the fixed id opens nothing: neither the person, nor the old session
    assert sessions[fixed] is None
    later = web_request("/home", cookie="sid=%s" % fixed)
    assert later.session().id() != new.id() and later.session()["current_user"] is None
    # the old object still answers the request that held it, without the person
    assert old_object["current_user"] is None
    # the new id is the visitor's from now on
    assert web_request("/home", cookie="sid=%s" % new.id()).session()["current_user"] == "marie"


def test_sign_in_is_refused_where_nobody_learns_the_new_id(sessions):
    request = web_request()
    del request.response_cookies()["sid"]
    with pytest.raises(RuntimeError):
        sign_in(request)
    assert request.session()["current_user"] is None
    bd = bluemail_session()
    request = web_request(cookie="sid=%s" % bd)
    request.set_session_id(bd, remove_old=False)
    with pytest.raises(RuntimeError):
        sign_in(request)
    assert sessions[bd] is not None
