"""Sentry metrics + error reporting, shared by Catbot's processes.

Two rules this module exists to enforce:

1. Everything here is a NO-OP when SENTRY_DSN is unset, so a fresh clone (and
   Anna, when she wants privacy) runs with zero telemetry and zero egress.
2. Every emit is wrapped in try/except. Telemetry must NEVER break the cat — a
   metrics backend having a bad day must not stop him answering.

`server.py` runs its own `sentry_sdk.init()` because it needs a FastAPI traces
sampler (the pet polls /api/pet_state 10x/second — see the comment there).
Non-web processes, i.e. the voice daemon, call `init_process()` below.
"""
import logging
import os

logger = logging.getLogger("catbot.metrics")

DSN = os.getenv("SENTRY_DSN", "").split("#")[0].strip()
ENABLED = bool(DSN)


def init_process(component: str, local_variables: bool = True,
                 traces_rate: float = 0.0) -> bool:
    """Initialize Sentry for a non-web Catbot process. Tracing is off by
    default — these processes serve no requests — but an agent process like
    the Discord bot passes traces_rate so its replies show up as agent runs.

    local_variables=False keeps stack-frame variables out of error reports.
    Use it where locals hold other people's words (the Discord bot's chat
    history and prompts), so a crash report can never carry their messages."""
    if not ENABLED:
        return False
    try:
        import sentry_sdk
        sentry_sdk.init(
            dsn=DSN,
            send_default_pii=os.getenv("SENTRY_SEND_PII", "0").strip()
            in ("1", "true", "yes"),
            enable_logs=True,
            traces_sample_rate=traces_rate,   # >0 only for agent processes (Discord)
            include_local_variables=local_variables,
        )
        sentry_sdk.set_tag("catbot.component", component)
        logger.info(f"Sentry enabled for '{component}' (metrics + errors)")
        return True
    except Exception:
        logger.exception("Sentry init failed — continuing without telemetry")
        return False


def _emit(kind: str, name: str, value: float, unit=None, attrs=None):
    if not ENABLED:
        return
    try:
        from sentry_sdk import metrics
        getattr(metrics, kind)(name, value, unit=unit,
                               attributes={k: v for k, v in (attrs or {}).items()
                                           if v is not None} or None)
    except Exception:
        pass                     # never let telemetry break the cat


def count(name: str, value: float = 1, **attrs):
    """Occurrences: wakes, requests, errors."""
    _emit("count", name, value, None, attrs)


def gauge(name: str, value: float, unit=None, **attrs):
    """A level at a point in time: mic loudness, queue depth."""
    _emit("gauge", name, value, unit, attrs)


def dist(name: str, value: float, unit="millisecond", **attrs):
    """A measured spread — latencies. Pass milliseconds unless unit says else."""
    _emit("distribution", name, value, unit, attrs)
