"""Поиск и картинки на бесплатных лимитах, когда ключ Gemini их не даёт.

Tavily: 1000 поисков в месяц. Cloudflare Workers AI: 10 000 единиц в день, это примерно 95 картинок.
"""
import base64
import io
import os

import httpx
from PIL import Image, ImageOps

TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").strip()
CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
CLOUDFLARE_API_TOKEN = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
IMAGE_MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
MAX_INPUT_SIDE = 511  # модель принимает фото меньше 512x512
MAX_INPUT_IMAGES = 4


class Refused(Exception):
    """Картинку остановил фильтр безопасности."""


def search_ready() -> bool:
    return bool(TAVILY_API_KEY)


def images_ready() -> bool:
    return bool(CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN)


async def search(query: str) -> list[dict]:
    """Возвращает [{"title", "url", "content"}], при сбое пустой список."""
    if not search_ready():
        return []
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(
                "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {TAVILY_API_KEY}"},
                json={"query": query[:390], "search_depth": "basic", "max_results": 6},
            )
        if r.status_code != 200:
            print(f"[tavily] status={r.status_code} body={r.text[:300]}")
            return []
        found = r.json().get("results") or []
    except (httpx.HTTPError, ValueError) as exc:
        print(f"[tavily] error: {exc!r}")
        return []
    return [
        {"title": str(x.get("title") or x["url"])[:200], "url": x["url"], "content": str(x.get("content") or "")[:2000]}
        for x in found if str(x.get("url") or "").startswith("https://")
    ]


def shrink(data: str) -> bytes:
    """Фото из base64 в JPEG меньше 512x512. Непонятный файл вызывает ValueError."""
    try:
        with Image.open(io.BytesIO(base64.b64decode(data))) as source:
            if source.width * source.height > 50_000_000:
                raise ValueError("слишком большое фото")
            picture = ImageOps.exif_transpose(source).convert("RGB")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("фото не читается") from exc
    picture.thumbnail((MAX_INPUT_SIDE, MAX_INPUT_SIDE))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=92)
    return out.getvalue()


async def draw(prompt: str, photos: list[bytes]) -> dict | None:
    """Возвращает {"mime", "data"} или None. Refused: сервис отклонил запрос."""
    if not images_ready():
        return None
    # Файлы и поля отправляются одной формой, даже если фото нет
    form = [("prompt", (None, prompt[:2000])), ("width", (None, "1024")), ("height", (None, "1024"))]
    form += [(f"input_image_{i}", (f"{i}.jpg", raw, "image/jpeg")) for i, raw in enumerate(photos[:MAX_INPUT_IMAGES])]
    url = f"https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/run/{IMAGE_MODEL}"
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(url, headers={"Authorization": f"Bearer {CLOUDFLARE_API_TOKEN}"}, files=form)
        if r.status_code != 200:
            print(f"[cloudflare] status={r.status_code} body={r.text[:300]}")
            if r.status_code == 400 and "flagged" in r.text:
                raise Refused
            return None
        body = r.json()
        data = (body.get("result") or body).get("image")
        raw = base64.b64decode(data or "")
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        print(f"[cloudflare] error: {exc!r}")
        return None
    if not raw:
        return None
    return {"mime": "image/png" if raw.startswith(b"\x89PNG") else "image/jpeg", "data": data}
