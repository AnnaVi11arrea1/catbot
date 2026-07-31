"""
Catbot Auth — Google sign-in + an email allow-list, for the hosted instance.

Anna signs in with her personal Google account; anyone else is refused unless
their email is in ALLOWLIST_FILE. This is the whole access model for
catbot.annavillarreal.com — there is no separate password or account system.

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
        client = request.client.host if request.client else ""
        if client in ("127.0.0.1", "::1"):
            return await call_next(request)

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
        return {"user": request.session.get("user")}
