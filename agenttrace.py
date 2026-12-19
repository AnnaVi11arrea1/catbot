"""
Sentry AI agent tracing for Catbot — every brain, every tool.

Why manual spans and not Sentry's Anthropic/OpenAI integrations or the Claude
SDK's built-in OpenTelemetry: Catbot talks to every model over plain httpx
(providers.py), and most of his thinking runs on local Ollama, which no
integration covers. So the spans are written here, once, following Sentry's
gen_ai conventions, and they show up in Sentry's Agents view for ALL brains.

The shape of one chat:

    /api/chat                         (FastAPI transaction, already traced)
    └─ invoke_agent Catbot            agent()
       ├─ chat qwen3:8b               traced_chat(): one per model call
       ├─ execute_tool web_search     tool()
       ├─ execute_tool web_fetch
       └─ chat qwen3:8b               (the follow-up answer)

PRIVACY. By default only metadata is recorded: models, token counts, timing,
finish reasons, tool names, sizes, ok/failed. Prompt and reply TEXT is only
attached when SENTRY_AI_CONTENT=1, and never for an agent run opened with
content=False (the Discord bot: those are other people's messages). Sentry's
own data-collection settings don't filter manually-set attributes, so this
module is the only gate — keep it that way.

Everything is a no-op when Sentry isn't initialized, and nothing in here is
allowed to raise into the caller: telemetry must never break the cat.
"""
import contextlib
import contextvars
import json
import logging
import os
import time

logger = logging.getLogger("catbot.agenttrace")

CONTENT = os.getenv("SENTRY_AI_CONTENT", "0").strip().lower() in ("1", "true", "yes")
_MAX_TEXT = 4000            # cap on any recorded text attribute

# state for the current asyncio task / thread
_agent = contextvars.ContextVar("catbot_agent", default=None)        # agent name
_content_ok = contextvars.ContextVar("catbot_content_ok", default=True)
_usage = contextvars.ContextVar("catbot_llm_usage", default=None)    # filled by providers


def _sdk():
    """sentry_sdk if a client is active, else None."""
    try:
        import sentry_sdk
        return sentry_sdk if sentry_sdk.get_client().is_active() else None
    except Exception:
        return None


def _record_content() -> bool:
    return CONTENT and _content_ok.get()


def _clip(text) -> str:
    text = text if isinstance(text, str) else json.dumps(text, default=str)
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT] + "…"


def _messages_json(messages) -> str:
    """Catbot's {role, content} list in Sentry's parts format, clipped."""
    out = []
    for m in messages or []:
        role = m.get("role", "user")
        out.append({"role": role if role in ("user", "assistant", "system", "tool") else "user",
                    "parts": [{"type": "text", "content": _clip(m.get("content", ""))}]})
    return json.dumps(out)


def _set(span, key, value):
    if span is None or value is None:
        return
    try:
        span.set_data(key, value)
    except Exception:
        pass


class _NullSpan:
    def set_data(self, *a, **k): pass
    def set_status(self, *a, **k): pass


@contextlib.contextmanager
def _span(op: str, name: str):
    sdk = _sdk()
    if sdk is None:
        yield _NullSpan()
        return
    try:
        cm = sdk.start_span(op=op, name=name)
        span = cm.__enter__()
    except Exception:
        yield _NullSpan()
        return
    exc_info = (None, None, None)
    try:
        yield span
    except BaseException as e:
        exc_info = (type(e), e, e.__traceback__)
        try:
            span.set_status("internal_error")
            span.set_data("error.type", type(e).__name__)
        except Exception:
            pass
        raise
    finally:
        try:
            cm.__exit__(*exc_info)
        except Exception:
            pass


@contextlib.contextmanager
def transaction(name: str, op: str = "catbot.agent"):
    """A root trace for processes that aren't web servers (the Discord bot),
    so agent spans have something to live in. Sampled by traces_sample_rate."""
    sdk = _sdk()
    if sdk is None:
        yield None
        return
    try:
        cm = sdk.start_transaction(name=name, op=op)
        tx = cm.__enter__()
    except Exception:
        yield None
        return
    exc_info = (None, None, None)
    try:
        yield tx
    except BaseException as e:
        exc_info = (type(e), e, e.__traceback__)
        raise
    finally:
        try:
            cm.__exit__(*exc_info)
        except Exception:
            pass


# ----------------------------------------------------------------- agent run
@contextlib.contextmanager
def agent(name: str = "Catbot", conversation_id: str | None = None,
          user_text: str | None = None, content: bool = True, **attrs):
    """One agent run (one chat turn). content=False forbids recording any
    prompt/reply text inside it, whatever SENTRY_AI_CONTENT says."""
    t_agent = _agent.set(name)
    t_content = _content_ok.set(content)
    try:
        with _span("gen_ai.invoke_agent", f"invoke_agent {name}") as span:
            _set(span, "gen_ai.operation.name", "invoke_agent")
            _set(span, "gen_ai.agent.name", name)
            for k, v in attrs.items():
                _set(span, k, v)
            if conversation_id:
                try:
                    import sentry_sdk.ai
                    sentry_sdk.ai.set_conversation_id(str(conversation_id))
                except Exception:
                    pass
            if user_text and _record_content():
                _set(span, "gen_ai.input.messages",
                     _messages_json([{"role": "user", "content": user_text}]))
            yield span
    finally:
        _content_ok.reset(t_content)
        _agent.reset(t_agent)


def agent_output(span, text: str):
    """Attach the final reply to an agent span (only when content is allowed)."""
    if text and _record_content():
        _set(span, "gen_ai.output.messages",
             _messages_json([{"role": "assistant", "content": text}]))


# ----------------------------------------------------------------- model calls
def report(response_model=None, input_tokens=None, output_tokens=None,
           finish_reason=None, response_id=None):
    """Providers call this after parsing an API response, so the chat span can
    record what actually happened. Several calls (e.g. Anthropic pause_turn
    rounds) add their tokens together."""
    u = _usage.get()
    if u is None:
        return
    if response_model:
        u["model"] = response_model
    if input_tokens is not None:
        u["in"] = u.get("in", 0) + int(input_tokens)
    if output_tokens is not None:
        u["out"] = u.get("out", 0) + int(output_tokens)
    if finish_reason:
        u["finish"] = str(finish_reason)
    if response_id:
        u["id"] = str(response_id)


# Sentry / OTel provider names, so model icons and cost lookups work
_PROVIDER_NAMES = {"anthropic": "anthropic", "openai": "openai",
                   "gemini": "gcp.gemini", "ollama": "ollama"}


def wrap_provider(provider):
    """Replace provider.chat with a traced version (one gen_ai.chat span per
    call). Safe to call once per provider instance."""
    inner = provider.chat
    if getattr(inner, "_catbot_traced", False):
        return provider

    async def traced_chat(messages, model=None, **kwargs):
        mdl = model or provider.default_model
        token = _usage.set({})
        t0 = time.perf_counter()
        try:
            with _span("gen_ai.chat", f"chat {mdl}") as span:
                _set(span, "gen_ai.operation.name", "chat")
                _set(span, "gen_ai.provider.name", _PROVIDER_NAMES.get(provider.name, provider.name))
                _set(span, "gen_ai.system", _PROVIDER_NAMES.get(provider.name, provider.name))
                _set(span, "gen_ai.request.model", mdl)
                _set(span, "gen_ai.agent.name", _agent.get())
                _set(span, "catbot.provider", provider.name)
                if kwargs.get("tools"):
                    _set(span, "gen_ai.tool.definitions",
                         json.dumps([{"name": t.get("name"), "type": t.get("type")}
                                     for t in kwargs["tools"]]))
                if _record_content():
                    _set(span, "gen_ai.input.messages", _messages_json(messages))
                reply = await inner(messages, model=model, **kwargs)
                u = _usage.get() or {}
                _set(span, "gen_ai.response.model", u.get("model") or mdl)
                if "in" in u:
                    _set(span, "gen_ai.usage.input_tokens", u["in"])
                if "out" in u:
                    _set(span, "gen_ai.usage.output_tokens", u["out"])
                if "in" in u or "out" in u:
                    _set(span, "gen_ai.usage.total_tokens", u.get("in", 0) + u.get("out", 0))
                if u.get("finish"):
                    _set(span, "gen_ai.response.finish_reasons", json.dumps([u["finish"]]))
                if u.get("id"):
                    _set(span, "gen_ai.response.id", u["id"])
                secs = time.perf_counter() - t0
                if u.get("out") and secs > 0:
                    _set(span, "gen_ai.response.tokens_per_second", round(u["out"] / secs, 1))
                _set(span, "gen_ai.response.streaming", False)
                if _record_content():
                    _set(span, "gen_ai.output.messages",
                         _messages_json([{"role": "assistant", "content": reply}]))
                return reply
        finally:
            _usage.reset(token)

    traced_chat._catbot_traced = True
    provider.chat = traced_chat
    return provider


# ----------------------------------------------------------------- tools
class _Tool:
    def __init__(self, span):
        self.span = span

    def result(self, value, ok: bool = True, **attrs):
        """Record how the tool went. Text only goes in when content is allowed."""
        _set(self.span, "catbot.tool.ok", bool(ok))
        if isinstance(value, str):
            _set(self.span, "catbot.tool.result_chars", len(value))
        for k, v in attrs.items():
            _set(self.span, f"catbot.tool.{k}", v)
        if not ok:
            try:
                self.span.set_status("internal_error")
            except Exception:
                pass
        if value is not None and _record_content():
            _set(self.span, "gen_ai.tool.call.result", _clip(value))


@contextlib.contextmanager
def tool(name: str, description: str = "", arguments: dict | None = None, **safe_attrs):
    """One tool execution. `arguments` may hold private text (queries,
    commands) and is only recorded when content is allowed; `safe_attrs` are
    non-sensitive facts (a URL's host, a whitelisted scan command) recorded
    always, under catbot.tool.*."""
    with _span("gen_ai.execute_tool", f"execute_tool {name}") as span:
        _set(span, "gen_ai.operation.name", "execute_tool")
        _set(span, "gen_ai.tool.name", name)
        _set(span, "gen_ai.agent.name", _agent.get())
        if description:
            _set(span, "gen_ai.tool.description", description)
        for k, v in safe_attrs.items():
            _set(span, f"catbot.tool.{k}", v)
        if arguments and _record_content():
            _set(span, "gen_ai.tool.call.arguments", _clip(json.dumps(arguments)))
        yield _Tool(span)
