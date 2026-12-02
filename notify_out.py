"""
Outbound notifications — a Windows toast on the desktop and an email in
Anna's inbox. Used by the sweepstakes scout the moment an entry succeeds.

Both are best-effort: a missing SMTP config or a non-Windows host just logs
and returns False, never raises into the caller.

Email setup (.env):
    CATBOT_SMTP_USER=you@gmail.com      # Gmail address that SENDS the mail
    CATBOT_SMTP_PASS=xxxx xxxx xxxx     # a Gmail App Password, not your login
    CATBOT_NOTIFY_EMAIL=                # recipient; blank = send to yourself
"""
import html
import logging
import os
import smtplib
import subprocess
import sys
from email.mime.text import MIMEText

logger = logging.getLogger("catbot.notify_out")

CREATE_NO_WINDOW = 0x08000000   # don't flash a console when toasting

_TOAST_PS = """
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml(@'
<toast><visual><binding template="ToastGeneric"><text>{title}</text><text>{message}</text></binding></visual></toast>
'@)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Catbot').Show(
    [Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def desktop_toast(title: str, message: str) -> bool:
    """Native Windows toast via PowerShell/WinRT — no extra packages."""
    if sys.platform != "win32":
        return False
    try:
        # XML-escape and keep it single-line so the here-string stays valid
        t = html.escape(" ".join(title.split()))[:80]
        m = html.escape(" ".join(message.split()))[:200]
        # NOTE: must be Windows PowerShell ("powershell"), not pwsh — the
        # WinRT type projection used here doesn't exist in PowerShell 7.
        p = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             _TOAST_PS.format(title=t, message=m)],
            capture_output=True, timeout=20, creationflags=CREATE_NO_WINDOW)
        if p.returncode != 0:
            logger.warning(f"desktop toast failed: {p.stderr[:300]}")
        return p.returncode == 0
    except Exception:
        logger.exception("desktop toast failed")
        return False


def send_email(subject: str, body: str) -> bool:
    """Plain-text email via SMTP (defaults to Gmail + App Password)."""
    user = os.getenv("CATBOT_SMTP_USER", "").strip()
    password = os.getenv("CATBOT_SMTP_PASS", "").strip()
    to = os.getenv("CATBOT_NOTIFY_EMAIL", "").strip() or user
    host = os.getenv("CATBOT_SMTP_HOST", "smtp.gmail.com").strip()
    try:
        port = int(os.getenv("CATBOT_SMTP_PORT", "587"))
    except ValueError:
        port = 587
    if not (user and password and to):
        logger.info("email skipped — CATBOT_SMTP_USER / CATBOT_SMTP_PASS "
                    "not configured in .env")
        return False
    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"], msg["From"], msg["To"] = subject, user, to
        with smtplib.SMTP(host, port, timeout=30) as s:
            s.starttls()
            s.login(user, password)
            s.send_message(msg)
        logger.info(f"email sent to {to}: {subject}")
        return True
    except Exception:
        logger.exception("email send failed")
        return False
