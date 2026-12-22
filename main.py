import asyncio
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import httpx

from creator_guard import ROXON_CREATOR_SYSTEM_PROMPT, roxon_resolve_creator_reply

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()

MAX_HISTORY_MESSAGES = 20
CREATOR_FULL_NAME = "Маъмуров Шохрух Шавкатчонович"
LITE_FALLBACK_TEXT = "Основные каналы сейчас недоступны (Roxon Lite)."
FREE_MODELS = {"flash", "lite"}


class ChatRequest(BaseModel):
    prompt: str = ""
    mode: str = "standard"
    model_id: str = "flash"
    plan: str = "free"
    chat_id: str | None = None
    messages: list = []
    lang: str | None = None


def resolve_effective_model(model_id: str, plan: str) -> tuple[str, bool]:
    requested = (model_id or "flash").strip().lower()
    tier = (plan or "free").strip().lower()
    if tier == "free" and requested not in FREE_MODELS:
        return "flash", True
    return requested, False


def build_system_prompt(mode: str) -> str:
    mode_hint = {
        "code": "Пиши чистый, рабочий код в блоках с указанием языка (например, ```html).",
        "deep": "Отвечай развёрнуто, структурированно и по шагам.",
        "best": "Давай максимально точный и качественный ответ без воды.",
    }.get((mode or "standard").strip().lower(), "")
    base = (ROXON_CREATOR_SYSTEM_PROMPT or "").replace(
        "Маъмуров Шохрух", CREATOR_FULL_NAME
    )
    return f"{base}\n{mode_hint}".strip()


def normalize_history(prompt: str, messages: list) -> list[dict]:
    items = []
    if isinstance(messages, list) and messages:
        for m in messages[-MAX_HISTORY_MESSAGES:]:
            if not isinstance(m, dict):
                continue
            role = (m.get("role") or "user").lower()
            text = m.get("content")
            if text is None:
                text = m.get("text", "")
            text = str(text or "").strip()
            if not text or text == LITE_FALLBACK_TEXT:
                continue
            norm_role = "assistant" if role in ("assistant", "model", "roxon") else "user"
            items.append({"role": norm_role, "content": text})

    clean_prompt = str(prompt or "").strip()
    if clean_prompt:
        if not items or items[-1]["role"] != "user" or items[-1]["content"] != clean_prompt:
            items.append({"role": "user", "content": clean_prompt})

    if not items:
        items.append({"role": "user", "content": "Привет"})
    return items


def build_gemini_contents(history: list[dict]) -> list[dict]:
    return [
        {
            "role": "model" if m["role"] == "assistant" else "user",
            "parts": [{"text": m["content"]}],
        }
        for m in history
    ]


async def call_gemini_with_retry(system_prompt: str, history: list[dict]) -> tuple[str | None, str | None]:
    if not GEMINI_API_KEY:
        return None, "missing GEMINI_API_KEY"
    url = (
        "[https://generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/)"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    )
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": build_gemini_contents(history),
    }
    delays = (0.8, 1.8)
    last_err = None
    async with httpx.AsyncClient(timeout=60) as client:
        for attempt in range(len(delays) + 1):
            try:
                r = await client.post(url, json=payload)
            except httpx.HTTPError as exc:
                last_err = f"net_err: {exc!r}"
                if attempt == len(delays):
                    return None, last_err
                await asyncio.sleep(delays[attempt])
                continue

            if r.status_code == 200:
                data = r.json()
                text = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                )
                return (text or "Пустой ответ"), None

            last_err = f"{r.status_code}: {r.text[:240]}"
            if r.status_code not in (429, 500, 502, 503, 504) or attempt == len(delays):
                return None, last_err
            await asyncio.sleep(delays[attempt])
    return None, last_err


async def call_openai_fallback(system_prompt: str, history: list[dict]) -> tuple[str | None, str | None]:
    if not OPENAI_API_KEY:
        return None, "missing OPENAI_API_KEY"
    url = "[https://api.openai.com/v1/chat/completions](https://api.openai.com/v1/chat/completions)"
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": OPENAI_MODEL,
        "messages": [{"role": "system", "content": system_prompt}, *history],
    }
    async with httpx.AsyncClient(timeout=60) as client:
        try:
            r = await client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            return None, f"net_err: {exc!r}"
        if r.status_code == 200:
            data = r.json()
            text = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
            )
            return (text or "Пустой ответ"), None
        return None, f"{r.status_code}: {r.text[:240]}"


@app.get("/")
@app.head("/")
def root():
    return {"service": "roxon-api", "status": "ok"}


@app.get("/health")
def health():
    return {
        "status": "ok",
        "gemini_configured": bool(GEMINI_API_KEY),
        "openai_configured": bool(OPENAI_API_KEY),
        "gemini_model": GEMINI_MODEL,
        "openai_model": OPENAI_MODEL,
    }


@app.post("/api/chat")
async def chat(req: ChatRequest):
    prompt = (req.prompt or "").strip()
    if not prompt and isinstance(req.messages, list) and req.messages:
        last = req.messages[-1]
        if isinstance(last, dict):
            prompt = str(last.get("content") or last.get("text") or "").strip()
    prompt = prompt or "Привет"

    effective_model, downgraded = resolve_effective_model(req.model_id, req.plan)

    guarded_reply = roxon_resolve_creator_reply(prompt, req.lang)
    if guarded_reply:
        return {
            "reply": guarded_reply,
            "provider": "roxon-guard",
            "model_id": effective_model,
            "downgraded": downgraded,
            "chat_id": req.chat_id,
        }

    system_prompt = build_system_prompt(req.mode)
    history = normalize_history(prompt, req.messages)

    gemini_reply, gemini_err = await call_gemini_with_retry(system_prompt, history)
    if gemini_reply:
        return {
            "reply": gemini_reply,
            "provider": "gemini",
            "model_id": effective_model,
            "downgraded": downgraded,
            "chat_id": req.chat_id,
        }

    openai_reply, openai_err = await call_openai_fallback(system_prompt, history)
    if openai_reply:
        return {
            "reply": openai_reply,
            "provider": "openai",
            "model_id": effective_model,
            "downgraded": downgraded,
            "chat_id": req.chat_id,
        }

    return {
        "reply": LITE_FALLBACK_TEXT,
        "provider": "lite",
        "model_id": effective_model,
        "downgraded": downgraded,
        "chat_id": req.chat_id,
        "debug_gemini": gemini_err,
        "debug_openai": openai_err,
    }
