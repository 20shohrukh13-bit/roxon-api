"""Кто пишет, какой у него тариф и сколько запросов осталось.

Тариф берётся только из подписанного токена Firebase (custom claim "plan").
Значению plan из тела запроса сервер не верит: его может подделать кто угодно.
"""
import asyncio
import os
import time
from collections import deque
from dataclasses import dataclass, field

import httpx
from fastapi import HTTPException, Request
from google.auth import exceptions as google_exceptions
from google.auth import jwt as google_jwt

FIREBASE_PROJECT_ID = os.getenv("FIREBASE_PROJECT_ID", "roxonai").strip()
CERTS_URL = "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
CERTS_TTL = 3600

# Потолок запросов в сутки на весь сайт: защита от неожиданного счёта за ИИ
GLOBAL_DAILY_LIMIT = int(os.getenv("GLOBAL_DAILY_LIMIT", "2000"))
PER_MINUTE_LIMIT = int(os.getenv("PER_MINUTE_LIMIT", "10"))
# Claude дороже, поэтому у него свои потолки: на человека и на весь сайт. Дальше отвечает Roxon Flash
CLAUDE_USER_DAILY_LIMIT = int(os.getenv("CLAUDE_USER_DAILY_LIMIT", "10"))
CLAUDE_DAILY_LIMIT = int(os.getenv("CLAUDE_DAILY_LIMIT", "200"))


@dataclass(frozen=True)
class Plan:
    id: str
    rank: int
    daily_limit: int
    history_messages: int
    # Сколько раз в день доступны отдельные модели и функции. Чего здесь нет, того нет в тарифе
    features: dict = field(default_factory=dict)


# Те же числа записаны в public/app.js (PLANS) и в описании тарифов. Меняйте их вместе.
# guest: посетитель без входа. Чат для него закрыт, работает только виджет на сайтах компаний.
PLANS = {
    "guest": Plan("guest", 0, 15, 16),
    "free": Plan("free", 1, 5, 16, {"model_pro": 5, "files": 1, "dictation": 5}),
    "pro": Plan("pro", 2, 150, 40, {
        "model_pro": 40, "search": 10, "image": 5, "files": 30, "dictation": 50,
    }),
    "roxon": Plan("roxon", 3, 400, 60, {
        "model_pro": 150, "model_neon": 25, "model_carbon": 10, "model_claude": CLAUDE_USER_DAILY_LIMIT,
        "build": 15, "search": 50, "image": 20, "files": 100, "python": 50, "video": 2,
        "voice": 10, "dictation": 100,
    }),
}


@dataclass(frozen=True)
class Caller:
    key: str
    plan: Plan


def api_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


_certs: dict = {}
_certs_expire = 0.0
_certs_lock = asyncio.Lock()


async def get_firebase_certs() -> dict:
    global _certs, _certs_expire
    async with _certs_lock:
        if not _certs or time.time() >= _certs_expire:
            try:
                async with httpx.AsyncClient(timeout=10) as client:
                    r = await client.get(CERTS_URL)
                    r.raise_for_status()
                    _certs = r.json()
                    _certs_expire = time.time() + CERTS_TTL
            except (httpx.HTTPError, ValueError) as exc:
                print(f"[auth] certs error: {exc!r}")
                raise api_error(503, "auth_unavailable", "Не удалось проверить вход. Попробуйте через минуту.")
        return _certs


def plan_from_claims(claims: dict) -> Plan:
    until = claims.get("plan_until")
    if until is not None:
        try:
            if float(until) < time.time():
                return PLANS["free"]
        except (TypeError, ValueError):
            return PLANS["free"]
    return PLANS.get(str(claims.get("plan") or "free"), PLANS["free"])


def client_ip(request: Request) -> str:
    # На Render весь трафик идёт через Cloudflare. В других местах заголовок можно подделать.
    if os.getenv("RENDER"):
        forwarded = request.headers.get("cf-connecting-ip")
        if forwarded:
            return forwarded.strip()
    return request.client.host if request.client else "unknown"


async def get_caller(request: Request) -> Caller:
    header = request.headers.get("authorization", "")
    if not header:
        return Caller(f"ip:{client_ip(request)}", PLANS["guest"])

    scheme, _, token = header.partition(" ")
    expired = api_error(401, "bad_token", "Сессия устарела. Обновите страницу и войдите снова.")
    if scheme.lower() != "bearer" or not token:
        raise expired
    certs = await get_firebase_certs()
    try:
        claims = google_jwt.decode(token, certs=certs, audience=FIREBASE_PROJECT_ID, clock_skew_in_seconds=10)
    except (ValueError, google_exceptions.GoogleAuthError):
        raise expired
    if claims.get("iss") != f"https://securetoken.google.com/{FIREBASE_PROJECT_ID}" or not claims.get("sub"):
        raise expired
    return Caller(f"uid:{claims['sub']}", plan_from_claims(claims))


class UsageLimiter:
    """Счётчики в памяти: обнуляются при перезапуске и не общие между копиями сервера."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.day = time.strftime("%Y-%m-%d", time.gmtime())
        self.total = 0
        self.claude_total = 0
        self.features: dict[tuple[str, str], int] = {}
        self.used: dict[str, int] = {}
        self.recent: dict[str, deque] = {}

    def _roll_day(self) -> None:
        if self.day != time.strftime("%Y-%m-%d", time.gmtime()):
            self.reset()

    def take(self, caller: Caller) -> None:
        self._roll_day()
        now = time.monotonic()
        recent = self.recent.setdefault(caller.key, deque())
        while recent and now - recent[0] > 60:
            recent.popleft()
        if len(recent) >= PER_MINUTE_LIMIT:
            raise api_error(429, "too_fast", "Слишком много сообщений подряд. Подождите минуту.")
        if self.used.get(caller.key, 0) >= caller.plan.daily_limit:
            raise api_error(429, "daily_limit", "Лимит тарифа на сегодня исчерпан. Он обновится завтра.")
        if self.total >= GLOBAL_DAILY_LIMIT:
            raise api_error(503, "site_limit", "Сегодня сервис перегружен. Попробуйте завтра.")
        recent.append(now)
        self.used[caller.key] = self.used.get(caller.key, 0) + 1
        self.total += 1

    def take_claude_site(self) -> bool:
        """Общий потолок Claude. Обратно не возвращаем: запрос мог быть платным, даже если ответа нет."""
        self._roll_day()
        if self.claude_total >= CLAUDE_DAILY_LIMIT:
            return False
        self.claude_total += 1
        return True

    def take_feature(self, caller: Caller, feature: str) -> bool:
        self._roll_day()
        key = (caller.key, feature)
        used = self.features.get(key, 0)
        if used >= caller.plan.features.get(feature, 0):
            return False
        self.features[key] = used + 1
        return True

    def refund_feature(self, caller: Caller, feature: str) -> None:
        key = (caller.key, feature)
        if self.features.get(key, 0) > 0:
            self.features[key] -= 1

    def refund(self, caller: Caller) -> None:
        """Ответа не было: возвращаем запрос в дневной лимит."""
        if self.used.get(caller.key, 0) > 0:
            self.used[caller.key] -= 1
            self.total = max(0, self.total - 1)

    def usage(self, caller: Caller) -> dict:
        self._roll_day()
        return {
            "used": self.used.get(caller.key, 0),
            "limit": caller.plan.daily_limit,
            "features": {
                name: {"used": self.features.get((caller.key, name), 0), "limit": limit}
                for name, limit in caller.plan.features.items()
            },
        }


limiter = UsageLimiter()
