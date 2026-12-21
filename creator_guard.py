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

MAX_HISTORY_MESSAGES = 24
CREATOR_FULL_NAME = "Маъмуров Шохрух Шавкатчонович"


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


def build_gemini_contents(prompt: str, messages: list) -> list:
    contents = []
    if isinstance(messages, list) and messages:
        for m in messages[-MAX_HISTORY_MESSAGES:]:
            if not isinstance(m, dict):
                continue
            role = (m.get("role") or "user").lower()
            text = m.get("content")
            if text is None:
                text = m.get("text", "")
            text = str(text or "").strip()
            if not text:
                continue
            gemini_role = "model" if role in ("assistant", "model", "roxon") else "user"
            contents.append({"role": gemini_role, "parts": [{"text": text}]})

    clean_prompt = str(prompt or "").strip()
    if clean_prompt:
        if (
            not contents
            or contents[-1]["role"] != "user"
            or contents[-1]["parts"][0]["text"] != clean_prompt
        ):
            contents.append({"role": "user", "parts": [{"text": clean_prompt}]})

    if not contents:
        contents.append({"role": "user", "parts": [{"text": "Привет"}]})
    return contents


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

    if GEMINI_API_KEY:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
        )
        payload = {
            "system_instruction": {
                "parts": [{"text": build_system_prompt()}]
            },
            "contents": build_gemini_contents(prompt, req.messages),
        }
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(url, json=payload)
            if r.status_code == 200:
                data = r.json()
                text = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                )
                return {"reply": text or "Пустой ответ", "provider": "gemini"}
    return {"reply": "Основные каналы сейчас недоступны (Roxon Lite).", "provider": "lite"}
