"""Извлечение текста из книг. Только стандартная библиотека Python.

Внешние программы (pdftotext, ebook-convert) используются, только если уже
установлены, и вызываются списком аргументов — без shell. Ничего не скачивается
и не устанавливается автоматически. Сеть не используется.
"""

from __future__ import annotations

import posixpath
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

SUPPORTED = {".pdf", ".epub", ".fb2", ".docx", ".txt", ".md", ".html", ".htm", ".rtf", ".mobi", ".azw", ".azw3"}

MAX_ZIP_MEMBER = 200 * 1024 * 1024  # защита от zip-бомб


class ExtractionError(Exception):
    pass


# ---------------------------------------------------------------- sanitize

_BIDI = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"))


def sanitize(text: str) -> str:
    """Убирает невидимые и управляющие символы (защита от спрятанных инструкций)."""
    text = unicodedata.normalize("NFC", text).translate(_BIDI)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip() + "\n"


# ---------------------------------------------------------------- HTML

class _HTMLText(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "section", "article", "blockquote", "pre",
             "h1", "h2", "h3", "h4", "h5", "h6", "title"}
    SKIP = {"script", "style", "head", "nav"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.heading: int | None = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif re.fullmatch(r"h[1-3]", tag):
            self.heading = int(tag[1])
            self.parts.append("\n\n" + "#" * self.heading + " ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif re.fullmatch(r"h[1-3]", tag):
            self.heading = None
            self.parts.append("\n\n")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(re.sub(r"\s+", " ", data) if self.heading else data)


def html_to_text(markup: str) -> str:
    p = _HTMLText()
    p.feed(markup)
    return re.sub(r"\n[ \t]+", "\n", "".join(p.parts))


# ---------------------------------------------------------------- formats

def _read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1251", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _zip_read(z: zipfile.ZipFile, name: str) -> bytes:
    info = z.getinfo(name)
    if info.file_size > MAX_ZIP_MEMBER:
        raise ExtractionError(f"слишком большой файл внутри архива: {name}")
    return z.read(name)


def extract_pdf(path: Path) -> str:
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(path.resolve()), "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        if r.returncode == 0 and r.stdout.strip():
            # pdftotext разделяет страницы символом \f — превратим в маркер страницы
            pages = r.stdout.split("\f")
            return "".join(f"\n[[page {i}]]\n{p}" for i, p in enumerate(pages, 1) if p.strip())
    try:
        import pypdf  # необязательная зависимость, если уже установлена
    except ImportError:
        pypdf = None
    if pypdf:
        reader = pypdf.PdfReader(str(path))
        out = [f"\n[[page {i}]]\n{(pg.extract_text() or '')}" for i, pg in enumerate(reader.pages, 1)]
        text = "".join(out)
        if re.sub(r"\[\[page \d+\]\]", "", text).strip():
            return text
    raise ExtractionError(
        "В PDF не найден текст. Либо это скан (нужно OCR, например `ocrmypdf`), "
        "либо не установлен pdftotext (`sudo apt install poppler-utils`).")


def extract_epub(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        container = ET.fromstring(_zip_read(z, "META-INF/container.xml"))
        opf_path = next(el.get("full-path") for el in container.iter() if el.tag.endswith("rootfile"))
        base = posixpath.dirname(opf_path)
        opf = ET.fromstring(_zip_read(z, opf_path))
        manifest = {el.get("id"): el.get("href") for el in opf.iter() if el.tag.endswith("item")}
        spine = [el.get("idref") for el in opf.iter() if el.tag.endswith("itemref")]
        parts = []
        for idref in spine:
            href = manifest.get(idref)
            if not href:
                continue
            name = posixpath.normpath(posixpath.join(base, unquote(href.split("#")[0])))
            try:
                markup = _zip_read(z, name).decode("utf-8", errors="replace")
            except KeyError:
                continue
            parts.append(html_to_text(markup))
        if not parts:
            raise ExtractionError("EPUB пустой или повреждён")
        return "\n\n".join(parts)


def extract_fb2(path: Path) -> str:
    data = path.read_bytes()
    if path.suffix == ".zip" or data[:2] == b"PK":
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.endswith(".fb2"))
            data = _zip_read(z, name)
    root = ET.fromstring(data)
    out: list[str] = []

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def walk(el, depth=0):
        tag = local(el.tag)
        if tag == "binary":
            return
        if tag == "title":
            title = " ".join("".join(p.itertext()).strip() for p in el)
            out.append("\n\n" + "#" * max(1, min(depth, 3)) + " " + title + "\n\n")
            return
        if tag in ("p", "v", "subtitle", "text-author"):
            out.append("".join(el.itertext()).strip() + "\n")
            return
        if tag == "empty-line":
            out.append("\n")
        for child in el:
            walk(child, depth + (1 if tag == "section" else 0))

    for body in root:
        if local(body.tag) == "body":
            walk(body, 0)
    return "".join(out)


def extract_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(_zip_read(z, "word/document.xml"))
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    out = []
    for p in root.iter(f"{w}p"):
        style = p.find(f"{w}pPr/{w}pStyle")
        text = "".join(t.text or "" for t in p.iter(f"{w}t"))
        sval = (style.get(f"{w}val") or "") if style is not None else ""
        m = re.search(r"(?:Heading|Заголовок)\s*(\d)", sval, re.I)
        out.append(("#" * int(m.group(1)) + " " + text) if m and text else text)
    return "\n\n".join(out)


def extract_rtf(path: Path) -> str:
    s = _read_text_file(path)
    s = re.sub(r"\\'([0-9a-f]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1251", "replace"), s)
    s = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) % 65536), s)
    s = re.sub(r"\\par[d]?", "\n", s)
    s = re.sub(r"\{\\\*[^{}]*\}", "", s)
    s = re.sub(r"\\[a-z]+-?\d* ?", "", s)
    return s.replace("{", "").replace("}", "")


def extract_calibre(path: Path) -> str:
    if not shutil.which("ebook-convert"):
        raise ExtractionError("Для MOBI/AZW нужен Calibre (`ebook-convert`). Или сконвертируйте книгу в EPUB.")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "book.txt"
        subprocess.run(["ebook-convert", str(path.resolve()), str(out)], capture_output=True, timeout=600)
        if not out.exists():
            raise ExtractionError("ebook-convert не смог прочитать файл")
        return out.read_text(encoding="utf-8", errors="replace")


def extract(path: Path) -> str:
    ext = path.suffix.lower()
    name = path.name.lower()
    if name.endswith(".fb2.zip"):
        ext = ".fb2"
    if ext not in SUPPORTED:
        raise ExtractionError(f"Формат {ext} не поддерживается. Поддерживаются: {', '.join(sorted(SUPPORTED))}")
    handlers = {
        ".pdf": extract_pdf, ".epub": extract_epub, ".fb2": extract_fb2, ".docx": extract_docx,
        ".rtf": extract_rtf, ".mobi": extract_calibre, ".azw": extract_calibre, ".azw3": extract_calibre,
        ".html": lambda p: html_to_text(_read_text_file(p)), ".htm": lambda p: html_to_text(_read_text_file(p)),
        ".txt": _read_text_file, ".md": _read_text_file,
    }
    text = sanitize(handlers[ext](path))
    if len(text.split()) < 50:
        raise ExtractionError("Извлечено меньше 50 слов — файл пустой, защищён DRM или это скан.")
    return text


# ---------------------------------------------------------------- chapters

_HEADING_PATTERNS = [
    r"#{1,3}\s+.+",
    r"(?:ГЛАВА|Глава|CHAPTER|Chapter|ЧАСТЬ|Часть|PART|Part)\s+([0-9IVXLCDM]+|[А-Яа-яA-Za-z]+)\b.{0,80}",
    r"(?:Введение|Предисловие|Заключение|Послесловие|Introduction|Preface|Conclusion|Epilogue|Prologue|Пролог|Эпилог)\s*",
    r"\d{1,2}\.\s+[A-ZА-ЯЁ][^.!?]{2,70}",
]
_HEADING_RE = re.compile(r"^\s*(?:" + "|".join(_HEADING_PATTERNS) + r")\s*$")


def split_chapters(text: str, max_words: int = 12000) -> list[dict]:
    """Делит текст на главы по заголовкам; если не нашёл — на куски по ~4000 слов."""
    lines = text.splitlines()
    marks = []
    for i, line in enumerate(lines):
        s = line.strip()
        if s and len(s) < 100 and _HEADING_RE.match(s):
            # заголовок должен быть отделён от текста пустой строкой или стоять в начале страницы
            prev = lines[i - 1].strip() if i else ""
            if not prev or prev.startswith("[[page"):
                marks.append(i)
    chapters: list[dict] = []
    if len(marks) >= 2:
        bounds = marks + [len(lines)]
        if marks[0] > 0:
            pre = "\n".join(lines[: marks[0]]).strip()
            if len(pre.split()) > 150:
                chapters.append({"title": "Начало", "text": pre})
        for a, b in zip(bounds, bounds[1:]):
            body = "\n".join(lines[a:b]).strip()
            title = lines[a].strip().lstrip("#").strip()
            if len(body.split()) < 80 and chapters:  # слишком короткая — приклеить к предыдущей
                chapters[-1]["text"] += "\n\n" + body
                continue
            chapters.append({"title": title, "text": body})
    if len(chapters) < 2:
        words = text.split()
        size = 4000
        chapters = [{"title": f"Часть {n + 1}", "text": " ".join(words[i:i + size])}
                    for n, i in enumerate(range(0, len(words), size))]
    # слишком длинные главы режем на части, чтобы их можно было прочитать целиком
    result = []
    for ch in chapters:
        if len(ch["text"].split()) <= max_words:
            result.append(ch)
            continue
        paras = ch["text"].split("\n\n")
        buf, part = [], 1
        for para in paras:
            buf.append(para)
            if sum(len(p.split()) for p in buf) >= max_words // 2:
                result.append({"title": f"{ch['title']} (ч. {part})", "text": "\n\n".join(buf)})
                buf, part = [], part + 1
        if buf:
            result.append({"title": f"{ch['title']} (ч. {part})" if part > 1 else ch["title"], "text": "\n\n".join(buf)})
    return result


def find_pages(text: str) -> tuple[int | None, int | None]:
    nums = [int(n) for n in re.findall(r"\[\[page (\d+)\]\]", text)]
    return (min(nums), max(nums)) if nums else (None, None)
