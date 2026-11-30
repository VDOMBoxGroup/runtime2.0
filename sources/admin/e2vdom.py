import sys
import json
import managers
from io import StringIO
from utils.structure import VDOM_structure

from utils.parsing import Parser, ParsingException, MissingAttributeError, UnexpectedAttributeValueError
# from startup.debug import debug, VDOM_CONFIG_1


class EventInfo(object):
    def __init__(self, event_source_id, event_name, event_parameters):
        self._event_source_id = event_source_id
        self._event_name = event_name
        self._event_parameters = event_parameters

    @property
    def event_source_id(self):
        return self._event_source_id

    @property
    def event_name(self):
        return self._event_name

    @property
    def event_parameters(self):
        return self._event_parameters


def calls_builder(parser):
    "legacy"  # select legacy builder mode
    def document_handler(name, attributes):
        if name == "Events" or name == "EVENTS":
            # <Events>
            structure = VDOM_structure(
                sid=None, appid=None, events=[], state=0)

            def events_handler(name, attributes):
                if name == "Application" or name == "APPLICATION":
                    # <Application>
                    try:
                        structure.appid = attributes.pop(u"ID")
                    except KeyError:
                        raise MissingAttributeError(u"ID")

                    parser.handle_elements(name, attributes)
                    # </Application>
                elif name == "Session" or name == "SESSION":
                    # <Session>
                    try:
                        structure.sid = attributes.pop(u"ID")
                    except KeyError:
                        raise MissingAttributeError(u"ID")
                    parser.handle_elements(name, attributes)
                    # </Session>
                elif name == "Event" or name == "EVENT":
                    # <Event>
                    try:
                        event_source_object_id = attributes.pop(u"ObjSrcID")
                    except KeyError:
                        try:
                            event_source_object_id = attributes.pop(
                                u"objSrcID")
                        except KeyError:
                            raise MissingAttributeError(u"ObjSrcID")
                    event_source_object_id = "-".join(
                        event_source_object_id[2:].split("_"))
                    try:
                        event_name = attributes.pop(u"Name")
                    except KeyError:
                        try:
                            event_name = attributes.pop(u"name")
                        except KeyError:
                            raise MissingAttributeError(u"Name")
                    event_parameters = {}

                    def event_handler(name, attributes):
                        if name == "Parameter" or name == "PARAMETER":
                            # <Parameter>
                            try:
                                parameter_name = attributes.pop(u"Name")
                            except KeyError:
                                try:
                                    parameter_name = attributes.pop(u"name")
                                except KeyError:
                                    raise MissingAttributeError(u"Name")

                            def parameter_handler(value):
                                event_parameters[parameter_name] = [value.replace('&quot;', '"').replace(
                                    '&gt;', '>').replace('&lt;', '<').replace('&amp;', '&').encode("utf8")]
                            parser.handle_value(
                                name, attributes, parameter_handler)
                            # </Parameter>
                        else:
                            parser.reject_elements(name, attributes)

                    def close_event_handler(name):
                        structure.events.append(
                            EventInfo(event_source_object_id,
                                      event_name, event_parameters)
                        )

                    parser.handle_elements(
                        name, attributes, event_handler, close_event_handler)
                    # </Event>
                elif name == "SharedVariables" or name == "SV":
                    # <SV>
                    def shared_variables_handler(value):
                        # TODO: Check replaces...
                        managers.request_manager.current.shared_variables = \
                            json.loads(value.replace('&quot;', '"').replace(
                                '&gt;', '>').replace('&lt;', '<').replace('&amp;', '&'))
                    parser.handle_value(
                        name, attributes, shared_variables_handler)
                    # </SV>
                elif name == "State" or name == "STATE":
                    # <Session>
                    try:
                        structure.state = int(attributes.pop(u"Value"))
                    except ValueError:
                        raise UnexpectedAttributeValueError(u"Value")
                    except KeyError:
                        try:
                            structure.state = int(attributes.pop(u"value"))
                        except ValueError:
                            raise UnexpectedAttributeValueError(u"Value")
                        except KeyError:
                            raise MissingAttributeError(u"Value")
                    parser.handle_elements(name, attributes)
                    # </Session>
                else:
                    parser.reject_elements(name, attributes)

            def close_events_handler(name):
                parser.accept(structure)
            parser.handle_elements(
                name, attributes, events_handler, close_events_handler)
            # </Events>
        else:
            parser.reject_elements(name, attributes)
    return document_handler


def disposable(session):
    """A session nothing used yet: the one made for this very request."""
    return session is not None and not session.on_start_executed \
        and not session.user and not session.bd_scope and len(session) == 0


# What a page is told when its events name another session than its cookie's,
# by where the request's session came from (request/request.py cookie_session).
# A reload helps only when the page loaded again will be in the session its
# next events come with: the browser sent one live session ("cookie"), or a
# dead one and is given a new cookie now ("expired") - unless the page's own
# session is one this browser was given and never sent back: it keeps a dead
# cookie and refuses new ones (another path, a frame), and every load would be
# "expired" again. Otherwise - no cookie kept at all, an id just replaced, two
# sessions - every load would get yet another session and an event sent on
# load would reload it without end: the page is told why instead, once.
RELOADING_SOURCES = ("cookie", "expired")
REFUSALS = {
    "new": "This page needs the cookies of this site: allow them, then reload the page.",
    "replaced": "Your session has changed: reload the page or sign in again.",
    "ambiguous": "This browser holds two sessions for this site: close the other tabs or "
                 "clear this site's cookies, then sign in again.",
}


def refusal(request, named):
    """The answer to events that name another session than the cookie's;
    `named` is the session they name, None when it is over."""
    source = request.session_source
    if source == "expired" and named is not None and not named.cookie_seen:
        source = "new"  # cookies not kept: the reason is the same
    if source in RELOADING_SOURCES:
        return b"<ACTIONS><SESSIONISOVER /></ACTIONS>"
    return b"<ERROR>%s</ERROR>" % REFUSALS[source].encode("utf-8")


def run(request):
    args = request.arguments().arguments()
    request.render_type = "e2vdom"
    datafield = args.get("datafield")
    sid = args.get("sid")
    if datafield:
        datafield = datafield[0]
    if sid and datafield:
        # debug(
        # u"- - - - - - - - - - - - - - - - - - - -\n"
        # u"%s\n"
        # u"- - - - - - - - - - - - - - - - - - - -\n" %
        # datafield)
        request.request_type = "action"
        try:
            ev = Parser(builder=calls_builder).parse(datafield)
        except ParsingException as error:
            debug("Unable to parse data: %s" % error)
            raise Exception("Unable to parse e2vdom data")
        app = request.application()
        # `sid` is the cookie's session (request/request.py). The events may
        # name another one only from a BlueMail page: its session travels in
        # the page, and the visitor's own session on this site, if the iframe
        # carried its cookie, stays as it was. Any other page naming another
        # session is refused: nothing runs, no session is changed or removed.
        if sid != ev.sid:
            # the getter, not session_exists: it drops an expired session,
            # which set_session_id would otherwise install as None
            target = managers.session_manager[ev.sid] if ev.sid else None
            if target is None or not target.bd_scope:
                debug("Event: the page names another session than its cookie's")
                request.write(refusal(request, target))
                return
            sid = ev.sid
            request.set_session_id(sid, remove_old=disposable(request.session()))
            request.sid = sid
            cookies = request.response_cookies()
            if "sid" in cookies:
                del cookies["sid"]
        # the state of the session the events are for, read once it is known:
        # read before, it came from the cookie's session - another one for
        # a BlueMail page
        # TODO: Check ev.state for correct values - may be incorrect state value
        try:
            state = request.session().states[ev.state]
        except (KeyError, IndexError, TypeError):
            state = None
        scope = request.session().bd_scope
        if scope:
            # its application, whatever the host's is
            if ev.appid != scope["application"]:
                debug("Event: BlueMail session used out of its application")
                request.write(b"<ACTIONS><SESSIONISOVER /></ACTIONS>")
                return
            if app is None or app.id != scope["application"]:
                request.set_application_id(scope["application"])
                app = request.application()
        if app is None:
            request.set_application_id(ev.appid)
            app = request.application()
        if app.id != ev.appid:
            debug("Event: Application mismatch")
        elif state is None:
            debug("Event: Unknown state")
        else:
            request.last_state = state
#            debug("INCOMING STATE: %s"%request.last_state["#"])
            request.add_header("Content-Type", "text/plain")
            r = {}
            err = None
            try:
                # print "E2VDOM >>>", ev.events
                if scope:
                    # a BlueMail page: its events go to its plugin, through
                    # the transport (admin/bluedynamic.py), and nowhere else
                    from admin import bluedynamic
                    r.update(bluedynamic.events(request, ev, scope))
                for event_info in ev.events if not scope else ():
                    obj = app.objects.catalog.get(event_info.event_source_id)
                    if obj is None:
                        debug("Event: Incorrect source object")
                        continue
                    h = app.events.catalog.get(
                        (event_info.event_source_id, event_info.event_name))  # all
                    if h is None:
                        debug("Event: No such event")
                        continue
                    # for callee in h.callees:
                    # print "CALLEE >>>", callee
                    for callee in h.callees:
                        if not callee.is_action:
                            continue
                        params = event_info.event_parameters
                        params.update({
                            "sender": [event_info.event_source_id],
                            "sender_event": [event_info.event_name]
                        })
                        request.arguments().arguments(params)
                        request.container_id = callee.owner
                        result = managers.engine.execute(callee, render=1)
                        for key in result:
                            k_ob = app.objects.catalog.get(key)
                            k_ob_parent_id = k_ob.parent.id if k_ob.parent else ""
                            r[key] = (result[key], k_ob_parent_id,
                                      k_ob.type.container, k_ob.type.id)
            except Exception:
                sys.excepthook(*sys.exc_info())
                from utils.tracing import format_exception_trace
                debug("E2VDOM Action Error:\n%s" % format_exception_trace())
                # import traceback
                # from StringIO import StringIO
                # err = StringIO()
                # debug("Error: %s" % str(e))
                # traceback.print_exc(file=err)

            if err:
                if VDOM_CONFIG_1["DEBUG"] == "1":
                    request.write(b"<ERROR>%s</ERROR>" % err.getvalue().replace('&', '&amp;').replace(
                        '<', '&lt;').replace('>', '&gt;').replace('"', '&quot;').encode())
                else:
                    request.write(b'<ERROR/>')
            else:
                if request.action_result:
                    request.write(
                        request.action_result.getvalue().encode("utf-8"))

                rr = StringIO()
                for key in r:
                    rr.write("""<OBJECT ID="%s" PARENT="%s" CONTAINER="%s" TYPE="%s"><![CDATA[%s]]></OBJECT>\n""" % (
                        key.replace("-", "_"), r[key][1].replace("-", "_"),
                        r[key][2], r[key][3], r[key][0].replace("]" + "]>", "]]" + "]]><![CD" + "ATA[>")))
                request.write(b"<ACTIONS>%s</ACTIONS>" %
                              rr.getvalue().encode("utf-8"))
                request.write(b"<SV>%s</SV>" % json.dumps(request.shared_variables).replace(
                    '&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;').encode())

#           debug("OUTCOMING STATE: %s"%(request.next_state or request.last_state)["#"])
            request.write(b"<STATE value=\"%d\"/>" %
                          (request.next_state or request.last_state)["#"])

            """
                print
                states=request.session().states
                for state in states: print state
                print
            """
