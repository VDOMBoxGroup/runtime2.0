"""session module"""

import time
from utils.exception import VDOM_exception_sec
import managers


class VDOM_session(dict):
    """session class"""

    def __init__(self, sid):
        """session constructor"""
        dict.__init__(self)

        self.__id = sid or managers.session_manager.get_unique_sid()
        self.context = {}
        self.on_start_executed = False
        self.__user = ""
        self.update()
        self.files = {}
        self.states = [{"#": 0}]
        # a BlueMail session (admin/bluedynamic.py): what it may act on and
        # until when; set by the server only, never from a script
        self.bd_scope = None
        # a SOAP session (soap/server.py open_session): used through its key
        # only, never named by a web page; set by the server only
        self.soap = False
        # whether a request ever came back with this session's cookie: a
        # session the browser never returned was given to a browser that
        # does not keep the cookie (admin/e2vdom.py refusal)
        self.cookie_seen = False

    def id(self):
        """access id property"""
        return self.__id

    def update(self):
        """update last access time"""
        self.__last_access = time.time()

    def is_expired(self, tout):
        """check if session is expired

        A BlueMail session has its own limits: a shorter idle time, and an
        end set from its ticket that no activity pushes back."""
        now = time.time()
        if self.bd_scope:
            return self.__last_access < now - self.bd_scope["inactivite"]                 or now > self.bd_scope["fin"]
        if self.__last_access < now - tout:
            return True
        return False

    def value(self, key, value=None):
        """access session values"""
        if value is not None:
            self[key] = value
            return value
        elif key in self:
            return self[key]
        else:
            return None

    def remove(self, key):
        """remove data"""
        self.__delitem__(key)

    def get_key_list(self):
        """get list of keys"""
        return list(self.keys())

    def __setitem__(self, key, value):
        self.update()
        if not isinstance(key, str):
            raise TypeError()
        dict.__setitem__(self, key, value)

    def __getitem__(self, key):
        self.update()
        if not isinstance(key, str):
            raise TypeError()
        if dict.__contains__(self, key):
            return dict.__getitem__(self, key)
        return None

    def __delitem__(self, key):
        self.update()
        if dict.__contains__(self, key):
            dict.__delitem__(self, key)

    def __contains__(self, key):
        self.update()
        if not isinstance(key, str):
            raise TypeError()
        return dict.__contains__(self, key)

    def get(self, key, default=None):
        self.update()
        if not isinstance(key, str):
            raise TypeError()
        return dict.get(self, key, default)

    def set_user(self, login, password, md5=False):
        if md5:
            if managers.user_manager.match_user_md5(login, password):
                self.__user = login
                return
        else:
            if managers.user_manager.match_user(login, password):
                self.__user = login
                return
        raise VDOM_exception_sec("Authentication failed")

    def __get_user(self):
        return self.__user

    user = property(__get_user)

    def clean_files(self):
        for uploaded_file in self.files.values():
            uploaded_file.remove()
