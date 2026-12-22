"""Education: Market News. Free headlines with a short lesson; the rules live in edu_news.py."""

import copy
import html
import json
import os
import time

import streamlit as st

import edu_db
import edu_news
import firebase_db
import firebase_sync

_DEMO_USER = "demo_guest"     # every demo visitor shares this username


@st.cache_data(ttl=900, show_spinner=False)
def _stories(topic: str) -> list:
    """Shared by all learners for 15 minutes. A failure raises, so it is never cached."""
    return edu_news.fetch_topic(topic)


@st.cache_data(ttl=60, show_spinner=False)
def _stories_or_none(topic: str):
    """None if the feed is down. Shared for a minute, so an outage costs one wait, not one per learner."""
    try:
        return _stories(topic)
    except edu_news.NewsUnavailable:
        return None


# The daily count lives in the learner's edu_progress.json. edu_db finds that file through one setting shared by
# everyone online, so two learners at the same moment could get each other's. Here the path is always explicit.
def _progress_path() -> str:
    return os.path.join(st.session_state["_quest_data_dir"], edu_db.EDU_PROGRESS_FILE)


def _read_file(path: str) -> dict:
    if not os.path.exists(path):
        return copy.deepcopy(edu_db.DEFAULT_PROGRESS)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _reads(username: str) -> list:
    if username == _DEMO_USER:
        return edu_news.reads_today(st.session_state.setdefault("_edu_news_demo", {}))
    try:
        with edu_db._lock:
            return edu_news.reads_today(_read_file(_progress_path()))
    except (OSError, ValueError):
        return []


def _open_story(username: str, story_id: str, has_pass: bool) -> None:
    """Check the allowance again on the saved count (another tab may have used it), note the read, then open."""
    if username == _DEMO_USER:
        progress = st.session_state.setdefault("_edu_news_demo", {})
        if not edu_news.can_open(edu_news.reads_today(progress), story_id, has_pass):
            return
        edu_news.record_read(progress, story_id)
    else:
        path = _progress_path()
        try:
            with edu_db._lock:
                progress = _read_file(path)
                if not edu_news.can_open(edu_news.reads_today(progress), story_id, has_pass):
                    return
                changed = edu_news.record_read(progress, story_id)
                if changed:
                    text = json.dumps(progress, indent=4)
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(text)
            if changed:
                firebase_sync.trigger_sync(username, path)
        except (OSError, ValueError) as exc:      # unreadable file: never overwrite it, just let them read
            print(f"[edu_news] Could not save the read count: {exc}")
    st.session_state.edu_news_open = story_id


def _has_pass(username: str) -> bool:
    """Same check, and same one-minute session cache, as the professional News page."""
    if not username:
        return False
    key = f"_ent_news_access_{username}"
    cached = st.session_state.get(key)
    if cached and time.time() - cached[1] < 60:
        return cached[0]
    # This check falls back to edu_db's shared setting, so point it at this learner right before asking.
    edu_db.set_data_dir(st.session_state["_quest_data_dir"], username=username)
    active = firebase_db.has_entitlement(username, "news_access")
    st.session_state[key] = (active, time.time())
    return active


def _render_css():
    st.html("""
    <style>
    .en-head h1 { margin: 0 0 4px; padding: 0; color: var(--q-text); font-size: 2rem; letter-spacing: -.03em; }
    .en-head p, .en-meta, .en-note { margin: 0; color: var(--q-text-3); font-size: .88rem; }
    .en-title { margin: 0 0 4px; color: var(--q-text); font-size: 1.02rem; font-weight: 650; line-height: 1.4; }
    .en-lesson { padding: 12px 0 4px; border-top: 1px solid var(--q-border); }
    .en-lesson h4 { margin: 10px 0 4px; padding: 0; color: var(--q-accent); font-size: .86rem; font-weight: 700; }
    .en-lesson p, .en-lesson li { margin: 0 0 4px; color: var(--q-text-2); font-size: .92rem; line-height: 1.5; }
    .en-lesson ul { margin: 0; padding-left: 18px; }
    .en-lesson strong { color: var(--q-text); }
    </style>
    """)


def _render_lesson(topic: str, story: dict):
    lesson = edu_news.TOPICS[topic]
    words = "".join(f"<li><strong>{html.escape(word)}:</strong> {html.escape(meaning)}</li>"
                    for word, meaning in edu_news.words_to_know(story["title"]))
    words_block = f"<h4>Words to know</h4><ul>{words}</ul>" if words else ""
    st.html(f"<div class='en-lesson'>{words_block}"
            f"<h4>Why this kind of news matters</h4><p>{html.escape(lesson['why'])}</p>"
            f"<h4>Ask yourself</h4><p>{html.escape(lesson['ask'])}</p></div>")
    st.link_button("Read the full story ↗", story["link"])


def _render_story(topic: str, story: dict, username: str, reads: list, has_pass: bool):
    is_open = st.session_state.get("edu_news_open") == story["id"]
    seen = " · Opened today" if story["id"] in reads else ""
    with st.container(border=True):
        text_col, button_col = st.columns([5, 1.3], vertical_alignment="center")
        with text_col:
            st.html(f"<div class='en-title'>{html.escape(story['title'])}</div>"
                    f"<div class='en-meta'>{html.escape(story['source'])} · "
                    f"{edu_news.time_ago(story['published'])}{seen}</div>")
        with button_col:
            if is_open:
                if st.button("Close", key=f"edu_news_close_{story['id']}", width="stretch"):
                    st.session_state.edu_news_open = None
                    st.rerun()
            elif st.button("Open", key=f"edu_news_open_{story['id']}", width="stretch",
                           disabled=not edu_news.can_open(reads, story["id"], has_pass)):
                _open_story(username, story["id"], has_pass)
                st.rerun()
        if is_open:
            _render_lesson(topic, story)


def render(_user_info=None):
    username = (_user_info or st.session_state.get("user_info", {})).get("username", "")
    _render_css()
    st.html("<div class='en-head'><h1>📰 Market News</h1>"
            "<p>Open a headline to learn the words in it and why it matters.</p></div>")

    topic = st.segmented_control(
        "Topic", list(edu_news.TOPICS), default="Markets", key="edu_news_topic",
        format_func=lambda name: f"{edu_news.TOPICS[name]['icon']} {name}", label_visibility="collapsed",
    ) or "Markets"

    with st.spinner("Getting the latest headlines..."):
        stories = _stories_or_none(topic)
    has_pass = _has_pass(username)
    reads = _reads(username)

    limit = edu_news.FREE_STORIES_PER_DAY
    if has_pass:
        st.caption("Your News pass is active, so there is no daily limit here.")
    elif len(reads) >= limit:
        st.info(f"You've opened all {limit} of today's free stories. You get {limit} more at midnight. "
                "You can still reopen today's stories while they're listed. A News pass removes the limit.")
    else:
        st.caption(f"{limit - len(reads)} of {limit} free stories left today. Reopening a story is free.")

    if stories is None:
        st.warning("The news feed isn't answering right now. Please try again in a minute.")
    elif not stories:
        st.info("No suitable stories on this topic in the last few days. Try another topic.")
    else:
        for story in stories:
            _render_story(topic, story, username, reads, has_pass)

    st.html("<p class='en-note'>For learning only. Nothing here is advice to buy, sell or hold anything. "
            "Headlines come from Google News and belong to their publishers.</p>")
