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


class ChatRequest(BaseModel):
    prompt: str = ""
    mode: str = "standard"
    model_id: str = "flash"
    messages: list = []
    lang: str | None = None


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
    prompt = req.prompt or "Привет"

    guarded_reply = roxon_resolve_creator_reply(prompt, req.lang)
    if guarded_reply:
        return {"reply": guarded_reply, "provider": "roxon-guard"}

    if GEMINI_API_KEY:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
        )
        payload = {
            "system_instruction": {
                "parts": [{"text": ROXON_CREATOR_SYSTEM_PROMPT}]
            },
            "contents": [{"parts": [{"text": prompt}]}],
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
