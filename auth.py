"""
Catbot Auth — Google sign-in + an email allow-list, for the hosted instance.

Anyone whose email is in ALLOWLIST_FILE can sign in with Google; everyone
else is refused. This is the whole access model for catbot.annavillarreal.com,
with no separate password or account system.

Catbot is multi-user (users.py): the owner (CATBOT_OWNER_EMAIL, else the first
allow-list line) keeps every feature and her existing data; every other
signed-in person is a guest with their own career desk, jobs, sweeps and
memory, and no access to the owner-only features in OWNER_ONLY below.

The allow-list is a plain text file (one email per line, case-insensitive),
re-read on every check so Anna can add someone by editing the file — no
restart needed.
"""
import os
import time
import logging
from pathlib import Path

from authlib.integrations.starlette_client import OAuth
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import RedirectResponse, JSONResponse
from starlette.requests import Request

import users

logger = logging.getLogger("catbot.auth")

ROOT = Path(__file__).parent
ALLOWLIST_FILE = ROOT / "allowed_emails.txt"

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
# built explicitly rather than from request.url_for(): the tunnel talks to
# this app over plain HTTP on localhost, so scheme-inferred URLs would come
# out as http:// and mismatch the https:// redirect URI registered with Google
PUBLIC_CALLBACK_URL = os.getenv("CATBOT_PUBLIC_URL", "").rstrip("/") + "/auth/callback"

oauth = OAuth()
oauth.register(
    name="google",
    client_id=GOOGLE_CLIENT_ID,
    client_secret=GOOGLE_CLIENT_SECRET,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

# paths reachable without a session — the login/callback dance itself, plus
# the favicon (browsers request it before any redirect logic runs)
PUBLIC_PATHS = {"/auth/login", "/auth/callback", "/auth/denied", "/favicon.ico"}

# Owner-only surfaces: things that act on the owner's own machine, home
# network, desktop pet, paid API keys or personal accounts. Guests get 403.
# (prefix, methods) — methods None means every method.
OWNER_ONLY = [
    ("/api/terminal", None), ("/terminal", None),
    ("/api/net", None),
    ("/api/studio", None), ("/api/creations", None), ("/creations", None),
    ("/api/council", None),
    ("/api/task", None),                       # also /api/tasks
    ("/api/monitor", None), ("/monitor", None),
    ("/api/look", {"POST"}), ("/api/voice", {"POST"}), ("/api/brain", {"POST"}),
    ("/api/pet_state", {"POST"}),
    ("/api/career/resumes/import", None),      # reads a folder on the server
    ("/sentry-debug", None),
]


def owner_only(path: str, method: str) -> bool:
    for prefix, methods in OWNER_ONLY:
        if (path == prefix or path.startswith(prefix + "/")
                or (prefix == "/api/task" and path.startswith("/api/tasks"))):
            if methods is None or method in methods:
                return True
    return False


def is_local(request: Request) -> bool:
    """A same-machine caller (the pet, ears, terminal window). Traffic that
    came through the Cloudflare tunnel ALSO reaches us from 127.0.0.1, so a
    request carrying forwarding headers is never treated as local, whatever
    the proxy-header handling made of its client address."""
    client = request.client.host if request.client else ""
    if client not in ("127.0.0.1", "::1"):
        return False
    h = request.headers
    return not (h.get("cf-connecting-ip") or h.get("x-forwarded-for")
                or h.get("cf-ray"))


def _load_allowlist() -> set[str]:
    try:
        lines = ALLOWLIST_FILE.read_text(encoding="utf-8").splitlines()
        return {ln.strip().lower() for ln in lines
                if ln.strip() and not ln.strip().startswith("#")}
    except FileNotFoundError:
        logger.warning(f"allow-list file missing at {ALLOWLIST_FILE} — "
                       "nobody will be able to sign in")
        return set()


def is_allowed(email: str) -> bool:
    return (email or "").strip().lower() in _load_allowlist()


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)

        # Loopback is exempt: on the desktop install the pet polls
        # /api/pet_state ~10x/sec, the ears daemon posts /api/chat, and the
        # terminal window feeds — none of which can hold a Google session.
        # Only same-machine processes can ever have a loopback source
        # address; tunnel/LAN/internet traffic still authenticates below.
        if is_local(request):
            return await call_next(request)            # runs as the owner

        user = request.session.get("user")
        if not user:
            if request.url.path.startswith("/api/"):
                return JSONResponse({"error": "not authenticated"}, 401)
            return RedirectResponse(url="/auth/login")

        # re-checked every request (not just at login) so removing an email
        # from the allow-list revokes access immediately, not just on next login
        if not is_allowed(user.get("email", "")):
            request.session.clear()
            if request.url.path.startswith("/api/"):
                return JSONResponse({"error": "not authorized"}, 403)
            return RedirectResponse(url="/auth/denied")

        # who this request is for: everything downstream (career desk, jobs,
        # sweeps, memory) resolves its data through users.current()
        u = users.for_email(user.get("email", ""), user.get("name", ""))
        users.remember(u)
        if not u.is_owner and owner_only(request.url.path, request.method):
            if request.url.path == "/api/terminal" and request.method == "GET":
                # the chat page polls this; a guest simply has no terminal
                return JSONResponse({"open": False, "disabled": True,
                                     "pending": None, "history": []})
            if request.url.path.startswith("/api/"):
                return JSONResponse(
                    {"error": "That's only available to Catbot's owner."}, 403)
            return RedirectResponse(url="/")
        users.set_current(u)
        return await call_next(request)


def register_auth_routes(app):
    @app.get("/auth/login")
    async def login(request: Request):
        return await oauth.google.authorize_redirect(request, PUBLIC_CALLBACK_URL)

    @app.get("/auth/callback", name="auth_callback")
    async def auth_callback(request: Request):
        token = await oauth.google.authorize_access_token(request)
        userinfo = token.get("userinfo") or {}
        email = (userinfo.get("email") or "").lower()
        if not userinfo.get("email_verified") or not is_allowed(email):
            logger.warning(f"login refused for {email or '(no email)'}")
            return RedirectResponse(url="/auth/denied")
        request.session["user"] = {
            "email": email,
            "name": userinfo.get("name", ""),
            "picture": userinfo.get("picture", ""),
            "ts": time.time(),
        }
        logger.info(f"login ok: {email}")
        return RedirectResponse(url="/")

    @app.get("/auth/denied")
    async def denied():
        return JSONResponse(
            {"error": "This Google account isn't on Catbot's allow-list."}, 403)

    @app.get("/auth/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse(url="/auth/login")

    @app.get("/api/me")
    async def me(request: Request):
        u = users.current()
        return {"user": request.session.get("user"),
                "is_owner": u.is_owner, "name": u.first_name}
