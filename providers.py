"""
Catbot Model Harness — provider adapters.

Every provider exposes the same interface:
    await provider.chat(messages, model=None) -> str
    await provider.list_models() -> list[str]

Providers are configured from .env. Ollama needs no key; the others are
skipped (marked unavailable) until their API key is present.

Note: Microsoft Copilot has no public chat API, so it can't be a backend.
The CUSTOM provider slot accepts any OpenAI-compatible endpoint (GitHub
Models, Azure OpenAI, Groq, LM Studio, ...) which covers most gaps.
"""
import os
import re
import logging
from typing import List, Dict, Optional
import httpx

import agenttrace   # Sentry gen_ai spans; no-op without SENTRY_DSN

logger = logging.getLogger("catbot.providers")

TIMEOUT = httpx.Timeout(300.0, connect=10.0)


def strip_thinking(text: str) -> str:
    """Remove reasoning-model chain-of-thought from a reply.
    Handles both well-formed <think>...</think> blocks and the case where
    the opening tag is missing and raw reasoning precedes a </think>."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


class Provider:
    """Base adapter. Subclasses set name/default_model and implement chat."""
    name: str = "base"
    default_model: str = ""

    def available(self) -> bool:
        return True

    async def list_models(self) -> List[str]:
        return [self.default_model]

    async def chat(self, messages: List[Dict[str, str]], model: Optional[str] = None) -> str:
        raise NotImplementedError


class OllamaProvider(Provider):
    def __init__(self, name: str = "ollama", host: Optional[str] = None,
                 model: Optional[str] = None):
        self.name = name
        self.host = host or os.getenv("OLLAMA_HOST", "http://localhost:11434")
        self.default_model = model or os.getenv("OLLAMA_MODEL", "qwen3:30b")

    async def list_models(self) -> List[str]:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                r = await client.get(f"{self.host}/api/tags")
                r.raise_for_status()
                return [m["name"] for m in r.json().get("models", [])]
        except Exception as e:
            logger.warning(f"Ollama list failed: {e}")
            return []

    async def chat(self, messages, model=None) -> str:
        payload = {
            "model": model or self.default_model,
            "messages": messages,
            "stream": False,
            "think": False,  # keep replies snappy; ignored by non-thinking models
            "options": {"num_predict": 4096},
        }
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(f"{self.host}/api/chat", json=payload)
            if r.status_code == 400 and "think" in r.text:
                payload.pop("think", None)
                r = await client.post(f"{self.host}/api/chat", json=payload)
            r.raise_for_status()
            data = r.json()
            agenttrace.report(response_model=data.get("model"),
                              input_tokens=data.get("prompt_eval_count"),
                              output_tokens=data.get("eval_count"),
                              finish_reason=data.get("done_reason"))
            return strip_thinking(data["message"]["content"])


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self):
        self.key = os.getenv("ANTHROPIC_API_KEY", "")
        self.default_model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5")

    def available(self) -> bool:
        return bool(self.key)

    async def list_models(self) -> List[str]:
        # current generation (Dec 2026): Sonnet 5.5 everyday, Opus 5.5 for hard
        # problems, Haiku 5.5 cheap and fast. ANTHROPIC_MODEL stays first.
        current = ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]
        return [self.default_model] + [m for m in current if m != self.default_model]

    async def chat(self, messages, model=None, tools=None) -> str:
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        payload = {
            "model": model or self.default_model,
            # A ceiling, not a target: current Claude models think first and
            # that counts toward it, so 4096 could cut a long draft short.
            "max_tokens": 16000,
            "messages": convo,
        }
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = tools
        headers = {
            "x-api-key": self.key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            # Server-side tools (web search) run on Anthropic's side; if the
            # server pauses a long tool turn (stop_reason "pause_turn"),
            # re-send with the partial content appended and it resumes.
            for _ in range(4):
                r = await client.post("https://api.anthropic.com/v1/messages",
                                      json=payload, headers=headers)
                r.raise_for_status()
                data = r.json()
                u = data.get("usage") or {}
                agenttrace.report(
                    response_model=data.get("model"), response_id=data.get("id"),
                    input_tokens=(u.get("input_tokens") or 0)
                    + (u.get("cache_read_input_tokens") or 0)
                    + (u.get("cache_creation_input_tokens") or 0),
                    output_tokens=u.get("output_tokens"),
                    finish_reason=data.get("stop_reason"))
                if data.get("stop_reason") != "pause_turn":
                    break
                payload["messages"] = convo + [
                    {"role": "assistant", "content": data.get("content", [])}]
            blocks = data.get("content", [])
            return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()


class OpenAICompatProvider(Provider):
    """OpenAI and anything speaking its chat/completions dialect."""

    def __init__(self, name: str, key_env: str, model_env: str,
                 default_model: str, base_url: str):
        self.name = name
        self.key = os.getenv(key_env, "")
        self.default_model = os.getenv(model_env, default_model)
        self.base_url = base_url.rstrip("/")

    def available(self) -> bool:
        return bool(self.key and self.base_url)

    async def chat(self, messages, model=None) -> str:
        payload = {
            "model": model or self.default_model,
            "messages": messages,
        }
        headers = {"Authorization": f"Bearer {self.key}"}
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(f"{self.base_url}/chat/completions",
                                  json=payload, headers=headers)
            r.raise_for_status()
            data = r.json()
            u = data.get("usage") or {}
            choice = data["choices"][0]
            agenttrace.report(response_model=data.get("model"), response_id=data.get("id"),
                              input_tokens=u.get("prompt_tokens"),
                              output_tokens=u.get("completion_tokens"),
                              finish_reason=choice.get("finish_reason"))
            return choice["message"]["content"].strip()


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self):
        self.key = os.getenv("GEMINI_API_KEY", "")
        self.default_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    def available(self) -> bool:
        return bool(self.key)

    async def chat(self, messages, model=None) -> str:
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = []
        for m in messages:
            if m["role"] == "system":
                continue
            contents.append({
                "role": "user" if m["role"] == "user" else "model",
                "parts": [{"text": m["content"]}],
            })
        payload = {
            "contents": contents,
            # Gemini 2.5+ "thinks" by default, adding 10s+ of latency —
            # turn it off; conversation speed matters more here
            "generationConfig": {"thinkingConfig": {"thinkingBudget": 0}},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        mdl = model or self.default_model
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{mdl}:generateContent?key={self.key}")
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(url, json=payload)
            if r.status_code == 400 and "thinking" in r.text.lower():
                payload.pop("generationConfig", None)
                r = await client.post(url, json=payload)
            r.raise_for_status()
            data = r.json()
            u = data.get("usageMetadata") or {}
            cands = data.get("candidates") or [{}]
            agenttrace.report(
                response_model=data.get("modelVersion") or mdl,
                response_id=data.get("responseId"),
                input_tokens=u.get("promptTokenCount"),
                output_tokens=(u.get("candidatesTokenCount") or 0)
                + (u.get("thoughtsTokenCount") or 0) if u else None,
                finish_reason=cands[0].get("finishReason"))
            candidates = data.get("candidates", [])
            if not candidates:
                return "(Gemini returned no answer — possibly blocked by safety filters)"
            parts = candidates[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts).strip()


def build_providers() -> Dict[str, Provider]:
    """Instantiate every provider; unavailable ones are kept but flagged."""
    providers: Dict[str, Provider] = {}
    provider_list = [OllamaProvider()]
    # Optional second Ollama endpoint — e.g. a beefier PC on the LAN, for
    # models too large to run on this machine. Opt-in: only appears if set.
    pc_host = os.getenv("OLLAMA_PC_HOST", "")
    if pc_host:
        provider_list.append(OllamaProvider(
            name="ollama-pc", host=pc_host,
            model=os.getenv("OLLAMA_PC_MODEL", "qwen3:30b")))
    for p in provider_list + [
        AnthropicProvider(),
        OpenAICompatProvider(
            "openai", "OPENAI_API_KEY", "OPENAI_MODEL",
            "gpt-5.1", "https://api.openai.com/v1"),
        GeminiProvider(),
        OpenAICompatProvider(
            "custom", "CUSTOM_API_KEY", "CUSTOM_MODEL",
            os.getenv("CUSTOM_MODEL", ""), os.getenv("CUSTOM_BASE_URL", "")),
    ]:
        providers[p.name] = agenttrace.wrap_provider(p)   # one gen_ai.chat span per call
    return providers
