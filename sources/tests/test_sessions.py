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
    monkeypatch.setattr(managers, "request_manager", SimpleNamespace(current=None), raising=False)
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
