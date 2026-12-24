import copy
import json
import os
import threading
import firebase_sync
import user_scope

_data_dir = None
_username = None
_lock = threading.Lock()
EDU_PROGRESS_FILE = "edu_progress.json"

LEVEL_PROGRESSION = [
    {"level": 1, "id": "level_1", "name": "Level 1 — First ₹1,000", "min_xp": 0, "next_xp": 350, "stage": "Start Investing"},
    {"level": 2, "id": "level_2", "name": "Level 2 — Grow Your Money", "min_xp": 350, "next_xp": 750, "stage": "Start Investing"},
    {"level": 3, "id": "level_3", "name": "Level 3 — Reach Your Goal", "min_xp": 750, "next_xp": 1250, "stage": "Start Investing"},
    {"level": 4, "id": "level_4", "name": "Level 4 — What's Your Style?", "min_xp": 1250, "next_xp": 1850, "stage": "Build Your Portfolio"},
    {"level": 5, "id": "level_5", "name": "Level 5 — Build Your Portfolio", "min_xp": 1850, "next_xp": 2550, "stage": "Build Your Portfolio"},
    {"level": 6, "id": "level_6", "name": "Level 6 — What Happens If...?", "min_xp": 2550, "next_xp": 3350, "stage": "Build Your Portfolio"},
    {"level": 7, "id": "level_7", "name": "Level 7 — News Detective", "min_xp": 3350, "next_xp": 4250, "stage": "Market Detective"},
    {"level": 8, "id": "level_8", "name": "Level 8 — Read the Market", "min_xp": 4250, "next_xp": 5250, "stage": "Market Detective"},
    {"level": 9, "id": "level_9", "name": "Level 9 — Market Storm", "min_xp": 5250, "next_xp": 6500, "stage": "Market Detective"},
    {"level": 10, "id": "level_tax", "name": "Level 10 — Tax & Market Master", "min_xp": 6500, "next_xp": None, "stage": "Standalone Challenge"},
]

def get_level_info(xp: int) -> dict:
    xp_val = int(xp or 0)
    for lvl in reversed(LEVEL_PROGRESSION):
        if xp_val >= lvl["min_xp"]:
            cur_min = lvl["min_xp"]
            nxt = lvl["next_xp"]
            if nxt is not None:
                progress_pct = min(100.0, max(0.0, ((xp_val - cur_min) / (nxt - cur_min)) * 100.0))
                needed_xp = nxt - xp_val
            else:
                progress_pct = 100.0
                needed_xp = 0
            return {
                "level_number": lvl["level"],
                "level_id": lvl["id"],
                "level_name": lvl["name"],
                "stage": lvl["stage"],
                "min_xp": cur_min,
                "next_xp": nxt,
                "needed_xp": needed_xp,
                "progress_pct": progress_pct
            }
    return get_level_info(0)

DEFAULT_PROGRESS = {
    "total_xp": 0,
    "virtual_balance": 15000.0,
    "quest_coins": 0,
    "entitlements": {},
    "badges": [],
    "completed_levels": [],
    "completed_articles": [],
    "bookmarks": [],
    "liked_videos": [],
    "current_level": "Level 1 — First ₹1,000",
    "last_education_section": "Learning Path",
    "last_portfolio_section": "Overview"
}

def set_data_dir(data_dir: str, username: str = None):
    global _data_dir, _username
    _data_dir = data_dir
    _username = username
    user_scope.remember(data_dir, username)

def _user_dir():
    """This session's own folder (see user_scope); the module setting outside a session."""
    return user_scope.current()[0] or _data_dir

def _user_name():
    return user_scope.current()[1] or _username

def _get_filepath() -> str:
    if not _user_dir():
        raise ValueError("edu_db data directory not set. Call set_data_dir first.")
    return os.path.join(_user_dir(), EDU_PROGRESS_FILE)

def _get_global_likes_filepath() -> str:
    if _user_dir():
        parent = os.path.dirname(_user_dir())
        return os.path.join(parent, "global_video_likes.json")
    return "global_video_likes.json"

def _load_global_likes() -> dict:
    fp = _get_global_likes_filepath()
    with _lock:
        if os.path.exists(fp):
            try:
                with open(fp, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                return {}
        return {}

def _save_global_likes(data: dict) -> None:
    fp = _get_global_likes_filepath()
    with _lock:
        try:
            with open(fp, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

def load_progress() -> dict:
    filepath = _get_filepath()
    with _lock:
        if not os.path.exists(filepath):
            return copy.deepcopy(DEFAULT_PROGRESS)
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                data = json.load(f)
                for k, v in copy.deepcopy(DEFAULT_PROGRESS).items():
                    data.setdefault(k, v)
                return data
        except Exception:
            return copy.deepcopy(DEFAULT_PROGRESS)

def get_video_likes(video_id: str) -> tuple[bool, int]:
    """Returns (is_liked_by_current_user, total_live_user_likes)."""
    prog = load_progress()
    user_liked = video_id in prog.get("liked_videos", [])
    global_likes = _load_global_likes()
    users_who_liked = global_likes.get(video_id, [])
    # Also ensure current user is synced
    if user_liked and _user_name() and _user_name() not in users_who_liked:
        users_who_liked.append(_user_name())
        global_likes[video_id] = users_who_liked
        _save_global_likes(global_likes)
    return (user_liked, len(users_who_liked))

def toggle_like(video_id: str) -> tuple[bool, int]:
    """Toggles like by current user and returns (is_now_liked, total_live_user_likes)."""
    prog = load_progress()
    liked_vids = prog.get("liked_videos", [])
    global_likes = _load_global_likes()
    users_who_liked = global_likes.get(video_id, [])
    uname = _user_name() or "user"

    if video_id in liked_vids:
        liked_vids.remove(video_id)
        if uname in users_who_liked:
            users_who_liked.remove(uname)
        is_liked = False
    else:
        liked_vids.append(video_id)
        if uname not in users_who_liked:
            users_who_liked.append(uname)
        is_liked = True

    prog["liked_videos"] = liked_vids
    save_progress(prog)
    global_likes[video_id] = users_who_liked
    _save_global_likes(global_likes)
    return (is_liked, len(users_who_liked))

def toggle_bookmark(article_id: str) -> bool:
    """Toggles bookmark status and returns True if now bookmarked, False otherwise."""
    prog = load_progress()
    bms = prog.get("bookmarks", [])
    if article_id in bms:
        bms.remove(article_id)
        is_bookmarked = False
    else:
        bms.append(article_id)
        is_bookmarked = True
    prog["bookmarks"] = bms
    save_progress(prog)
    return is_bookmarked

def complete_article(article_id: str, xp_award: int = 50) -> int:
    """Marks article as completed and awards XP if not already completed. Returns total XP."""
    prog = load_progress()
    comp = prog.get("completed_articles", [])
    if article_id not in comp:
        comp.append(article_id)
        prog["completed_articles"] = comp
        save_progress(prog)
        # Route XP through centralized award_xp for streak + level tracking
        return award_xp(xp_award, "video_watched")
    return prog.get("total_xp", 0)


def award_xp(amount: int, source: str = "general") -> int:
    """Centralized XP award — updates total_xp, level, activity_dates, and syncs.
    
    Sources: 'quiz_pass', 'video_watched', 'trade_executed', 'tax_case_solved',
             'badge_earned', 'first_trade_bonus', 'perfect_score_bonus'
    Returns the new total XP.
    """
    from datetime import date
    prog = load_progress()
    prog["total_xp"] = prog.get("total_xp", 0) + amount
    # Update level
    level_info = get_level_info(prog["total_xp"])
    prog["current_level"] = level_info["level_name"]
    # Track activity dates for streak calculation
    today = date.today().isoformat()
    activity_dates = prog.get("activity_dates", [])
    if today not in activity_dates:
        activity_dates.append(today)
        # Keep last 90 days only
        activity_dates = sorted(activity_dates)[-90:]
    prog["activity_dates"] = activity_dates
    # Track XP sources for auditing
    xp_log = prog.get("xp_log", [])
    xp_log.append({"amount": amount, "source": source, "date": today})
    prog["xp_log"] = xp_log[-200:]  # Keep last 200 entries
    save_progress(prog)
    return prog["total_xp"]


def save_progress(data: dict) -> None:
    filepath = _get_filepath()
    with _lock:
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4)

    if _user_name():
        try:
            firebase_sync.trigger_sync(_user_name(), filepath)
        except Exception as e:
            print(f"Warning: Failed to sync edu progress to Firebase: {e}")

def get_last_education_section() -> str:
    """Returns the user's last visited Education sub-page, defaulting to 'Learning Path'."""
    try:
        prog = load_progress()
        sec = prog.get("last_education_section")
        if sec == "Wallet":
            return "Shop"
        valid_edu = ["Learning Path", "Library", "Virtual Trading", "Leaderboard", "Badges", "Tax Detective", "MICHAEL", "TOM", "Shop"]
        if sec in valid_edu:
            return sec
    except Exception:
        pass
    return "Learning Path"

def set_last_education_section(section: str) -> None:
    """Persists the user's last visited Education sub-page."""
    if section == "Wallet":
        section = "Shop"
    valid_edu = ["Learning Path", "Library", "Virtual Trading", "Leaderboard", "Badges", "Tax Detective", "MICHAEL", "TOM", "Shop"]
    if section in valid_edu:
        try:
            prog = load_progress()
            if prog.get("last_education_section") != section:
                prog["last_education_section"] = section
                save_progress(prog)
        except Exception:
            pass

def get_last_portfolio_section() -> str:
    """Returns the user's last visited Portfolio sub-page, defaulting to 'Overview'."""
    try:
        prog = load_progress()
        sec = prog.get("last_portfolio_section")
        if sec == "Wallet":
            return "Shop"
        valid_prof = ["Overview", "Planner", "Analytics", "Projections", "Insights", "News", "Activity", "Chat", "MICHAEL", "Shop"]
        if sec in valid_prof:
            return sec
    except Exception:
        pass
    return "Overview"

def set_last_portfolio_section(section: str) -> None:
    """Persists the user's last visited Portfolio sub-page."""
    if section == "Wallet":
        section = "Shop"
    valid_prof = ["Overview", "Planner", "Analytics", "Projections", "Insights", "News", "Activity", "Chat", "MICHAEL", "Shop"]
    if section in valid_prof:
        try:
            prog = load_progress()
            if prog.get("last_portfolio_section") != section:
                prog["last_portfolio_section"] = section
                save_progress(prog)
        except Exception:
            pass

def add_virtual_balance(amount: float) -> float:
    """Adds to the virtual balance and returns the new total."""
    prog = load_progress()
    current = prog.get("virtual_balance", 0.0)
    new_balance = current + amount
    prog["virtual_balance"] = new_balance
    save_progress(prog)
    return new_balance


def is_module_completed(module_id: str = "module_5") -> bool:
    """Return True if every topic in *module_id* is in completed_levels.

    Two pass strategy:
    1. Fast path: if module_id itself appears as a string in completed_levels.
    2. Slow path: load education_catalog.json, find the matching module entry,
       collect every topic["topic"] title, and check all are present.
    Returns False on any exception (missing file, bad JSON, etc.).
    """
    try:
        prog = load_progress()
        completed = prog.get("completed_levels", [])
        if not isinstance(completed, list):
            completed = list(completed) if completed else []

        # Fast path
        if module_id in completed:
            return True

        # Slow path — read catalogue
        import json as _json
        import os as _os
        # edu_db.py lives at <project_root>/edu_db.py;
        # education_catalog.json lives at <project_root>/quest_app/education_catalog.json
        _here = _os.path.dirname(_os.path.abspath(__file__))
        catalog_path = _os.path.join(_here, "quest_app", "education_catalog.json")
        if not _os.path.exists(catalog_path):
            return False

        with open(catalog_path, "r", encoding="utf-8") as _f:
            catalog = _json.load(_f)

        # Find the module entry
        module_entry = None
        for entry in catalog:
            if entry.get("module_id") == module_id or entry.get("level_id") == module_id:
                module_entry = entry
                break

        if module_entry is None:
            return False

        topics = module_entry.get("topics", [])
        if not topics:
            return False

        topic_titles = [t.get("topic", "") for t in topics if t.get("topic")]
        if not topic_titles:
            return False

        return all(title in completed for title in topic_titles)

    except Exception:
        return False
