"""Чтение прикреплённых файлов.

Текст, код, Word, Excel и PowerPoint превращаются в текст здесь, поэтому их понимает любая модель.
PDF, картинки, звук и видео передаются модели как есть.
"""
import base64
import binascii
import io
import re
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

MAX_FILES = 6
MAX_TOTAL_BYTES = 15 * 1024 * 1024
MAX_TEXT_CHARS = 120_000
MAX_XML_BYTES = 40 * 1024 * 1024  # защита от архивов, которые распаковываются в гигабайты

MEDIA = {
    "pdf": ("document", "application/pdf"),
    "png": ("image", "image/png"),
    "jpg": ("image", "image/jpeg"),
    "jpeg": ("image", "image/jpeg"),
    "webp": ("image", "image/webp"),
    "heic": ("image", "image/heic"),
    "mp3": ("audio", "audio/mp3"),
    "wav": ("audio", "audio/wav"),
    "m4a": ("audio", "audio/m4a"),
    "ogg": ("audio", "audio/ogg"),
    "flac": ("audio", "audio/flac"),
    "weba": ("audio", "audio/webm"),
    "mp4": ("video", "video/mp4"),
    "webm": ("video", "video/webm"),
    "mov": ("video", "video/mov"),
}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


class FileError(ValueError):
    """Текст ошибки можно показать пользователю."""


@dataclass
class Prepared:
    text: str  # текст файлов для запроса
    media: list  # {"type", "mime_type", "data"} для модели


def _xml(archive: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if archive.getinfo(name).file_size > MAX_XML_BYTES:
        raise FileError("внутри слишком много данных")
    return ElementTree.fromstring(archive.read(name))


def _numbered(archive: zipfile.ZipFile, pattern: str) -> list[str]:
    found = [(int(m.group(1)), n) for n in archive.namelist() if (m := re.fullmatch(pattern, n))]
    return [name for _, name in sorted(found)]


def _docx(archive: zipfile.ZipFile) -> str:
    lines = []
    for p in _xml(archive, "word/document.xml").iter(f"{W}p"):
        parts = []
        for node in p.iter():
            if node.tag == f"{W}t":
                parts.append(node.text or "")
            elif node.tag in (f"{W}tab", f"{W}br"):
                parts.append(" ")
        lines.append("".join(parts))
    return "\n".join(lines)


def _pptx(archive: zipfile.ZipFile) -> str:
    slides = []
    for i, name in enumerate(_numbered(archive, r"ppt/slides/slide(\d+)\.xml"), 1):
        lines = ["".join(t.text or "" for t in p.iter(f"{A}t")) for p in _xml(archive, name).iter(f"{A}p")]
        slides.append(f"Слайд {i}\n" + "\n".join(line for line in lines if line.strip()))
    return "\n\n".join(slides)


def _xlsx(archive: zipfile.ZipFile) -> str:
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        shared = ["".join(t.text or "" for t in si.iter(f"{S}t")) for si in _xml(archive, "xl/sharedStrings.xml")]
    out, size = [], 0
    for i, name in enumerate(_numbered(archive, r"xl/worksheets/sheet(\d+)\.xml"), 1):
        out.append(f"Лист {i}")
        for row in _xml(archive, name).iter(f"{S}row"):
            cells = []
            for c in row.iter(f"{S}c"):
                if c.get("t") == "inlineStr":
                    value = "".join(t.text or "" for t in c.iter(f"{S}t"))
                else:
                    v = c.find(f"{S}v")
                    value = (v.text or "") if v is not None else ""
                    if c.get("t") == "s" and value:
                        value = shared[int(value)]
                if value:
                    cells.append(f"{c.get('r', '')}: {value}")
            if cells:
                out.append(" | ".join(cells))
                size += len(out[-1])
            if size > MAX_TEXT_CHARS:
                return "\n".join(out)
    return "\n".join(out)


OFFICE = {"docx": _docx, "pptx": _pptx, "xlsx": _xlsx}


def _plain_text(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw[:4096]:
        raise FileError("этот формат не поддерживается")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="replace")


def prepare_files(files: list[tuple[str, str]]) -> Prepared:
    """files: пары (имя, содержимое в base64)."""
    if len(files) > MAX_FILES:
        raise FileError(f"Можно прикрепить не больше {MAX_FILES} файлов.")
    texts, media, total, left = [], [], 0, MAX_TEXT_CHARS
    for raw_name, data in files:
        name = re.sub(r"\s+", " ", raw_name)[:120]
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise FileError(f"{name}: файл повреждён.")
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise FileError("Файлы вместе не должны быть больше 15 МБ.")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext in MEDIA:
            kind, mime = MEDIA[ext]
            media.append({"type": kind, "mime_type": mime, "data": data})
            continue
        try:
            if ext in OFFICE:
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    text = OFFICE[ext](archive)
            else:
                text = _plain_text(raw)
        except FileError as exc:
            raise FileError(f"{name}: {exc}.")
        except (zipfile.BadZipFile, KeyError, IndexError, ValueError, ElementTree.ParseError, RuntimeError):
            raise FileError(f"{name}: не удалось прочитать файл.")
        text = text.strip()
        note = "\n[Файл длинный, показано только начало]" if len(text) > left else ""
        text = text[:left]
        left -= len(text)
        texts.append(f"--- Файл: {name} ---\n{text or '[В файле нет текста]'}{note}")
    return Prepared("\n\n".join(texts), media)
