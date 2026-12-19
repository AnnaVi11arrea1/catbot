"""
Per-user data folders for the Jobs section.

Anna (the owner) keeps her job/career files exactly where they always were:
jobs.json and career/ at the repo root. Every jobs-only guest account (see
auth.py's JOBS_ALLOWLIST_FILE) gets its own folder, users/<email-slug>/,
holding its own jobs.json and career/ — so their searches, saved jobs,
résumés and applications never mix with Anna's or each other's.

Which folder is "current" is a ContextVar, set per request by
auth.AuthMiddleware from the signed-in session. Context vars follow asyncio
tasks and asyncio.to_thread, so background drafting started by a request
keeps writing to that request's user. Default ("") = the owner, which is
what loopback callers, the desktop pet, apply_bot.py and the background
loops get unless they opt into a guest with as_user().
"""
import contextvars
import re
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).parent
USERS_DIR = ROOT / "users"

_user: contextvars.ContextVar[str] = contextvars.ContextVar("catbot_data_user", default="")


def current() -> str:
    """The guest email whose data is in use, or "" for the owner."""
    return _user.get()


def set_user(email: str):
    """Switch the current context to a guest's data (or "" for the owner).
    Returns a token for reset_user()."""
    return _user.set((email or "").strip().lower())


def reset_user(token) -> None:
    _user.reset(token)


@contextmanager
def as_user(email: str):
    token = set_user(email)
    try:
        yield
    finally:
        reset_user(token)


def slug(email: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", email.strip().lower()).strip("_") or "user"


def path(owner_path: Path, guest_rel: str) -> Path:
    """owner_path for Anna; users/<slug>/<guest_rel> for a guest."""
    u = current()
    return owner_path if not u else USERS_DIR / slug(u) / guest_rel
