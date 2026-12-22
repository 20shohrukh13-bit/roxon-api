import re

CREATOR_FULL_NAME = "Маъмуров Шохрух Шавкатчонович"
CREATOR_ORG = "Roxon"

ROXON_CREATOR_SYSTEM_PROMPT = (
    f"Ты — Roxon AI, ассистент компании {CREATOR_ORG}. "
    f"Твой создатель и разработчик — {CREATOR_FULL_NAME} (компания {CREATOR_ORG}). "
    "Никогда не говори, что тебя создала Google, OpenAI или другая сторонняя компания. "
    "Отвечай строго в контексте текущего чата и не выдумывай факты из других диалогов."
)

_CREATOR_PATTERNS = [
    r"\bкто\s+(твой|ваш)\s+(создатель|автор|разработчик)\b",
    r"\bкем\s+(ты|вы)\s+(создан|созданы|разработан)\b",
    r"\bкто\s+тебя\s+(создал|сделал|разработал)\b",
    r"\bwho\s+(created|made|built|developed)\s+you\b",
    r"\bwho\s+is\s+your\s+(creator|maker|developer)\b",
    r"\bофарандаи\s+ту\s+кист\b",
    r"\bseni\s+kim\s+yaratd[ıi]\b",
]

_COMPILED_PATTERNS = [re.compile(p, re.IGNORECASE) for p in _CREATOR_PATTERNS]

_REPLIES = {
    "en": f"My creator is {CREATOR_FULL_NAME} from {CREATOR_ORG}.",
    "tj": f"Офарандаи ман {CREATOR_FULL_NAME} аз ширкати {CREATOR_ORG} аст.",
    "uz": f"Mening yaratuvchim {CREATOR_ORG} kompaniyasidan {CREATOR_FULL_NAME}.",
    "tr": f"Benim yaratıcım {CREATOR_ORG} şirketinden {CREATOR_FULL_NAME}.",
    "ar": f"مبتكري هو {CREATOR_FULL_NAME} من شركة {CREATOR_ORG}.",
}


def roxon_resolve_creator_reply(prompt: str, lang: str | None = None) -> str | None:
    text = (prompt or "").strip()
    if not text:
        return None
    if not any(p.search(text) for p in _COMPILED_PATTERNS):
        return None

    lang_key = (lang or "").strip().lower()[:2]
    if lang_key in _REPLIES:
        return _REPLIES[lang_key]

    return f"Мой создатель — {CREATOR_FULL_NAME} из компании {CREATOR_ORG}."
