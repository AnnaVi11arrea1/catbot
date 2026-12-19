"""
Catbot users: who a request is for, and where that person's data lives.

Catbot started as Anna's alone. On the hosted instance more than one person
can sign in (Google login + allowed_emails.txt), so every piece of personal
data is now scoped to the signed-in user:

    owner  (CATBOT_OWNER_EMAIL, else the FIRST line of allowed_emails.txt)
           keeps the original layout: career/, jobs.json, sweeps.json and the
           Obsidian vault's Catbot/ folder. Nothing moves, nothing migrates.
    guest  (anyone else on the allow-list) gets users/<slug>/ with the same
           files inside, plus users/<slug>/memory/ instead of the vault.

The current user rides a ContextVar. The auth middleware sets it per request;
asyncio tasks and asyncio.to_thread copy it automatically, so background work
started by a request stays with the person who started it. With no auth
(the LAN-only desktop install) everybody is the owner, exactly as before.

Modules keep their old module-level names, but those names are now proxies
that resolve per user at use time:

    DIR = users.upath("career", is_dir=True)    # career.py
    status = users.per_user(lambda: {...})      # per-user state dict
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("catbot.users")

ROOT = Path(__file__).parent
USERS_DIR = ROOT / "users"
ALLOWLIST_FILE = ROOT / "allowed_emails.txt"
# Jobs-only guests: same Google sign-in, their own data, but only the Jobs
# page. Same format as allowed_emails.txt. An email in both counts as full.
JOBS_ALLOWLIST_FILE = ROOT / "jobs_users.txt"


def read_list(path: Path) -> set[str] | None:
    """Emails in an allow-list file, or None if the file doesn't exist."""
    try:
        return {ln.strip().lower() for ln in path.read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith("#")}
    except FileNotFoundError:
        return None


def _first_allowed() -> str:
    try:
        for ln in ALLOWLIST_FILE.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                return ln.lower()
    except FileNotFoundError:
        pass
    return ""


def slug_for(email: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", email.strip().lower()).strip("-") or "guest"


@dataclass(frozen=True)
class User:
    email: str
    name: str
    is_owner: bool
    jobs_only: bool = False     # listed in jobs_users.txt: the Jobs page only

    @property
    def key(self) -> str:
        """Stable id for per-user state: 'owner' or the guest's slug."""
        return "owner" if self.is_owner else slug_for(self.email)

    @property
    def home(self) -> Path:
        """Root that per-user relative paths hang off."""
        return ROOT if self.is_owner else USERS_DIR / self.key

    @property
    def first_name(self) -> str:
        n = (self.name or "").strip().split()
        if n:
            return n[0]
        return (self.email.split("@")[0] or "friend").title()


OWNER_EMAIL = (os.getenv("CATBOT_OWNER_EMAIL", "").strip().lower()
               or _first_allowed())
OWNER = User(email=OWNER_EMAIL, name=os.getenv("CATBOT_OWNER_NAME", "Anna"),
             is_owner=True)


def for_email(email: str, name: str = "") -> User:
    """The User for a signed-in email. Without a known owner email (no
    allow-list: the desktop install) everyone is the owner."""
    email = (email or "").strip().lower()
    if not OWNER_EMAIL or not email or email == OWNER_EMAIL:
        return OWNER
    return User(email=email, name=name or "", is_owner=False,
                jobs_only=role(email) == "jobs")


def role(email: str) -> str:
    """'owner', 'guest' (full guest), 'jobs' (Jobs page only) or '' (not
    allowed). Both files are re-read on every call, so editing them takes
    effect immediately."""
    email = (email or "").strip().lower()
    if not email:
        return ""
    full = read_list(ALLOWLIST_FILE) or set()
    if email in full:
        return "owner" if email == OWNER_EMAIL else "guest"
    if email in (read_list(JOBS_ALLOWLIST_FILE) or set()):
        return "jobs"
    return ""


def _initial() -> User:
    # subprocesses (apply_bot.py…) inherit their user through the environment
    env = os.getenv("CATBOT_USER_EMAIL", "").strip()
    return for_email(env) if env else OWNER


_current: contextvars.ContextVar[User] = contextvars.ContextVar(
    "catbot_user", default=_initial())


def current() -> User:
    return _current.get()


def is_owner() -> bool:
    return _current.get().is_owner


def set_current(user: User) -> contextvars.Token:
    return _current.set(user)


@contextmanager
def use(user: User):
    tok = _current.set(user)
    try:
        yield user
    finally:
        _current.reset(tok)


async def run_as(user: User, coro_fn, *args, **kwargs):
    """Run a coroutine function as `user` (for background loops)."""
    with use(user):
        return await coro_fn(*args, **kwargs)


# ------------------------------------------------------------ guest registry

_reg_lock = threading.Lock()


def remember(user: User) -> None:
    """Record a guest on first sight, so background loops (daily job hunt,
    sweeps) know whom to run for even while they're signed out."""
    if user.is_owner:
        return
    meta = user.home / "user.json"
    if meta.exists():
        return
    with _reg_lock:
        user.home.mkdir(parents=True, exist_ok=True)
        meta.write_text(json.dumps({"email": user.email, "name": user.name},
                                   indent=1), encoding="utf-8")
        logger.info(f"new Catbot user: {user.email} -> {user.home}")


def guests() -> list[User]:
    """Every guest that has ever signed in (and is still on an allow-list,
    when one exists)."""
    if not USERS_DIR.exists():
        return []
    full, jobs = read_list(ALLOWLIST_FILE), read_list(JOBS_ALLOWLIST_FILE)
    allowed = None if full is None and jobs is None else (full or set()) | (jobs or set())
    out = []
    for meta in sorted(USERS_DIR.glob("*/user.json")):
        try:
            d = json.loads(meta.read_text(encoding="utf-8"))
        except Exception:
            continue
        email = (d.get("email") or "").lower()
        if not email or (allowed is not None and email not in allowed):
            continue
        u = for_email(email, d.get("name", ""))
        if not u.is_owner:
            out.append(u)
    return out


def everyone() -> list[User]:
    return [OWNER, *guests()]


# ------------------------------------------------------------------ proxies

class UserPath(os.PathLike):
    """A path relative to the current user's home, resolved at use time.

    Supports what the modules do with their old Path constants: `/`,
    attribute access (read_text, exists, glob…), str() and os.fspath()."""

    def __init__(self, rel: str, is_dir: bool = False):
        self._rel = rel
        self._is_dir = is_dir

    def resolve_now(self) -> Path:
        p = current().home / self._rel
        # make the folder (or a file's folder) on first use, so a new user's
        # first write just works
        (p if self._is_dir else p.parent).mkdir(parents=True, exist_ok=True)
        return p

    def __fspath__(self) -> str:
        return str(self.resolve_now())

    def __str__(self) -> str:
        return str(self.resolve_now())

    def __repr__(self) -> str:
        return f"UserPath({self._rel!r} -> {self.resolve_now()})"

    def __truediv__(self, other) -> Path:
        return self.resolve_now() / other

    def __getattr__(self, name):
        return getattr(self.resolve_now(), name)

    def __eq__(self, other):
        return self.resolve_now() == (other.resolve_now()
                                      if isinstance(other, UserPath) else other)

    def __hash__(self):
        return hash(self._rel)


def upath(rel: str, is_dir: bool = False) -> UserPath:
    return UserPath(rel, is_dir)


class PerUser:
    """One object per user, made lazily by `factory()`; the proxy forwards
    attribute and item access to the current user's object. Works for state
    dicts (status["running"], status.update(...)) and for stores."""

    def __init__(self, factory):
        self._factory = factory
        self._objs: dict[str, object] = {}
        self._lock = threading.Lock()

    def for_user(self, user: User | None = None):
        key = (user or current()).key
        obj = self._objs.get(key)
        if obj is None:
            with self._lock:
                obj = self._objs.get(key)
                if obj is None:
                    obj = self._objs[key] = self._factory()
        return obj

    def get_current(self):
        return self.for_user()

    def __getattr__(self, name):
        return getattr(self.for_user(), name)

    def __getitem__(self, k):
        return self.for_user()[k]

    def __setitem__(self, k, v):
        self.for_user()[k] = v

    def __contains__(self, k):
        return k in self.for_user()

    def __iter__(self):
        return iter(self.for_user())

    def __len__(self):
        return len(self.for_user())


def per_user(factory) -> PerUser:
    return PerUser(factory)
