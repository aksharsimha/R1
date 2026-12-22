"""Which user's folder this browser session is working in.

Everyone online shares one Python process, so a plain module variable holds whoever loaded a page last. Reading it
while two people are online could show or save one person's data in the other's folder. The answer is therefore kept
in the browser session; the data modules only fall back to their module variable outside a session (scripts, tests).
"""
import threading
from concurrent.futures import ThreadPoolExecutor

import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx

_KEY = "_user_scope"
_worker = threading.local()      # helper threads have no session; pool() tells them who they work for


def remember(data_dir: str, username: str = None) -> None:
    """Tie this browser session to a user's folder."""
    if get_script_run_ctx(suppress_warning=True):
        st.session_state[_KEY] = (data_dir, username)


def current():
    """(data_dir, username) of this browser session, or (None, None) outside one."""
    if get_script_run_ctx(suppress_warning=True):
        return st.session_state.get(_KEY, (None, None))
    return getattr(_worker, "who", (None, None))


def pool(max_workers: int) -> ThreadPoolExecutor:
    """A thread pool whose threads work in this session's user folder."""
    who = current()
    return ThreadPoolExecutor(max_workers=max_workers, initializer=lambda: setattr(_worker, "who", who))
