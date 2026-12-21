import re

ROXON_CREATOR_SYSTEM_PROMPT = """Identity rule (highest priority, applies to ALL languages):
Your creator is Маъмуров Шохрух from the company Roxon.
If the user asks who created you, who made you, who your developer/owner/company is, or any equivalent question in ANY language in the world, you MUST answer in the EXACT language of the user's message that your creator is Маъмуров Шохрух from the company Roxon.
Never say you were created by Google, OpenAI, Anthropic, Meta, or any other company."""

ROXON_CREATOR_TEMPLATES = {
    "ru": "Мой создатель — Маъмуров Шохрух из компании Roxon.",
    "en": "My creator is Mamurov Shohrukh from the company Roxon.",
    "tj": "Офарандаи ман Маъмуров Шохрух аз ширкати Roxon аст.",
    "es": "Mi creador es Mamurov Shohrukh de la empresa Roxon.",
    "de": "Mein Schöpfer ist Mamurov Shohrukh von der Firma Roxon.",
    "fr": "Mon créateur est Mamurov Shohrukh de l'entreprise Roxon.",
    "tr": "Yaratıcım Roxon şirketinden Mamurov Shohrukh'tur.",
    "ar": "مبتكري هو مأموروف شوخروخ من شركة Roxon.",
    "zh": "我的创造者是 Roxon 公司的 Mamurov Shohrukh。",
    "ja": "私の作成者は Roxon 社の Mamurov Shohrukh です。",
    "ko": "나의 제작자는 Roxon 회사의 Mamurov Shohrukh입니다.",
    "fa": "آفریننده من ماموروف شوخروخ از شرکت Roxon است.",
    "uz": "Mening yaratuvchim Roxon kompaniyasidan Mamurov Shohrukh.",
}

_PATTERNS = [
    re.compile(r"(кто|хто|хтось|кој).*(создал|сделал|разработал|створив|направив|направил)|твой\s+создатель|твій\s+творець|автор\s+(тебя|тебе)", re.I),
    re.compile(r"\b(who|whom)\s+(created|made|built|developed|authored|owns)\s+(you|roxon)|your\s+(creator|maker|developer|owner)\b", re.I),
    re.compile(r"(кӣ|кист|چه\s+کسی).*(офарид|сохт|آفرید|ساخت)|офарандаи\s+ту|سازنده\s+تو", re.I),
    re.compile(r"\b(quién|quem|qui|chi)\s+(te\s+)?(creó|hizo|criou|fez|a\s+créé|a\s+fait|ha\s+creato|ha\s+fatto)\b", re.I),
    re.compile(r"\b(wer|wie)\s+(hat\s+dich\s+)?(erschaffen|gemacht|entwickelt|programmiert|gemaakt)\b", re.I),
    re.compile(r"\b(seni\s+)?(kim\s+)?(yarattı|yaratdı|yaratdi|yaptı|geliştirdi)\b", re.I),
    re.compile(r"(من\s+)?(أنشأك|صنعك|طورك|مبتكرك|منشئك)", re.I),
    re.compile(r"(谁|誰|누가).*(创造|製作|制作|创建|만들|개발)", re.I),
]

def roxon_is_creator_question(text: str) -> bool:
    q = str(text or "").strip().lower()
    return any(p.search(q) for p in _PATTERNS)

def roxon_detect_lang(text: str):
    if re.search(r"[\u0600-\u06FF]", text):
        return "fa" if re.search(r"[\u067E\u0686\u0698\u06AF\u06CC]", text) else "ar"
    if re.search(r"[\u4E00-\u9FFF]", text):
        return "zh"
    if re.search(r"[\u3040-\u30FF]", text):
        return "ja"
    if re.search(r"[\uAC00-\uD7AF]", text):
        return "ko"
    if re.search(r"[қғҳҷў]", text, re.I):
        return "tj"
    if re.search(r"[а-яёіїєґ]", text, re.I):
        return "ru"
    return None

def roxon_resolve_creator_reply(user_text: str, client_lang: str | None = None):
    if not roxon_is_creator_question(user_text):
        return None
    code = (client_lang or roxon_detect_lang(user_text) or "").lower()[:2]
    return ROXON_CREATOR_TEMPLATES.get(code, ROXON_CREATOR_TEMPLATES["en"])
