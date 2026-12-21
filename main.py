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

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

MAX_HISTORY_MESSAGES = 20
CREATOR_FULL_NAME = "Маъмуров Шохрух Шавкатчонович"
LITE_FALLBACK_TEXT = "Основные каналы сейчас недоступны (Roxon Lite)."


class ChatRequest(BaseModel):
    prompt: str = ""
    mode: str = "standard"
    model_id: str = "flash"
    messages: list = []
    lang: str | None = None


def build_system_prompt() -> str:
    base = (ROXON_CREATOR_SYSTEM_PROMPT or "").replace(
        "Маъмуров Шохрух", CREATOR_FULL_NAME
    )
    extra = (
        f" Создатель и разработчик Roxon AI — {CREATOR_FULL_NAME} "
        f"(компания Roxon). Всегда учитывай контекст предыдущих сообщений в чате."
    )
    return f"{base}\n{extra}".strip()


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
    contents = []
    for m in history:
        gemini_role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": gemini_role, "parts": [{"text": m["content"]}]})
    return contents


async def call_gemini_with_retry(system_prompt: str, history: list[dict]) -> str | None:
    if not GEMINI_API_KEY:
        return None
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    )
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": build_gemini_contents(history),
    }
    delays = (0.8, 1.8)
    async with httpx.AsyncClient(timeout=60) as client:
        for attempt in range(len(delays) + 1):
            r = await client.post(url, json=payload)
            if r.status_code == 200:
                data = r.json()
                text = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                )
                return text or "Пустой ответ"
            if r.status_code not in (429, 500, 502, 503, 504) or attempt == len(delays):
                return None
            await asyncio.sleep(delays[attempt])
    return None


async def call_openai_fallback(system_prompt: str, history: list[dict]) -> str | None:
    if not OPENAI_API_KEY:
        return None
    url = "https://api.openai.com/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": OPENAI_MODEL,
        "messages": [{"role": "system", "content": system_prompt}, *history],
    }
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(url, headers=headers, json=payload)
        if r.status_code == 200:
            data = r.json()
            text = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
            )
            return text or "Пустой ответ"
    return None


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

    guarded_reply = roxon_resolve_creator_reply(prompt, req.lang)
    if guarded_reply:
        guarded_reply = guarded_reply.replace("Маъмуров Шохрух", CREATOR_FULL_NAME)
        return {"reply": guarded_reply, "provider": "roxon-guard"}

    system_prompt = build_system_prompt()
    history = normalize_history(prompt, req.messages)

    gemini_reply = await call_gemini_with_retry(system_prompt, history)
    if gemini_reply:
        return {"reply": gemini_reply, "provider": "gemini"}

    openai_reply = await call_openai_fallback(system_prompt, history)
    if openai_reply:
        return {"reply": openai_reply, "provider": "openai"}

    return {"reply": LITE_FALLBACK_TEXT, "provider": "lite"}
