#!/usr/bin/env python3
"""Личная библиотека книг для Claude: импорт, список, поиск, генерация навыков.

Команды:
  import <файл> [--slug S] [--title T] [--author A] [--tags a,b]   добавить книгу
  list                                                             список книг
  show <slug>                                                      оглавление и статус конспектов
  search <запрос> [--book slug] [--limit N]                        поиск по конспектам и тексту
  chapter <slug> <N>                                               путь к тексту главы
  status <slug>                                                    какие конспекты/линзы готовы
  make-skill <slug>                                                отдельная команда /<slug>
  remove <slug> [--yes]                                            удалить книгу
  resplit <slug> --toc FILE [--offset N]                           перерезать главы по оглавлению
                                                                   (строки «Название | страница»)
  group <slug> --pattern REGEX [--keep REGEX]                      склеить мелкие разделы в главы:
                                                                   новая глава начинается с раздела,
                                                                   чьё название подходит под REGEX
  index                                                            пересобрать library/INDEX.md

Только стандартная библиотека. Сеть не используется.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from extractors import ExtractionError, extract, find_pages, split_chapters  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent
LENSES_DIR = SKILL_DIR / "lenses"


def repo_root() -> Path:
    for p in [Path.cwd(), *Path.cwd().parents]:
        if (p / ".git").exists():
            return p
    return SKILL_DIR.parent.parent.parent


def library_dir() -> Path:
    """Где лежит библиотека: $BOOK_SKILLS_LIBRARY; иначе library/ репозитория, в котором лежит сам навык;
    иначе library/ в корне текущего git-репозитория.

    Если навык установлен глобально (~/.claude/skills/book-skills) и переменная не задана,
    а текущая папка не git-репозиторий — используется ~/book-library.
    """
    env = os.environ.get("BOOK_SKILLS_LIBRARY")
    if env:
        return Path(env).expanduser()
    # навык подключён ссылкой из клона репозитория (~/.claude/skills/book-skills -> ~/capricorn013/...):
    # берём библиотеку из того же репозитория, где лежит сам навык
    home_repo = SKILL_DIR.parent.parent.parent
    if (home_repo / ".git").exists() and (home_repo / "library").is_dir():
        return home_repo / "library"
    # навык загружен архивом (например, в чат claude.ai) вместе с библиотекой внутри
    if (SKILL_DIR / "library").is_dir():
        return SKILL_DIR / "library"
    for p in [Path.cwd(), *Path.cwd().parents]:
        if (p / ".git").exists():
            return p / "library"
    return Path.home() / "book-library"


LIBRARY = library_dir()

_TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                     "a b v g d e e zh z i y k l m n o p r s t u f h ts ch sh sch _ y _ e yu ya".split()))


def slugify(s: str) -> str:
    s = "".join(_TRANSLIT.get(c, c) for c in s.lower()).replace("_", "")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:50].strip("-") or "book"


def safe_slug(slug: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", slug):
        sys.exit(f"Неверное имя книги: {slug!r} (только латиница, цифры, дефис)")
    return slug


def load_meta(slug: str) -> dict:
    f = LIBRARY / safe_slug(slug) / "book.json"
    if not f.exists():
        sys.exit(f"Книга {slug!r} не найдена. Список: books.py list")
    return json.loads(f.read_text(encoding="utf-8"))


def save_meta(meta: dict) -> None:
    f = LIBRARY / meta["slug"] / "book.json"
    f.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ensure_library() -> None:
    LIBRARY.mkdir(exist_ok=True)
    gi = LIBRARY / ".gitignore"
    if not gi.exists():
        gi.write_text(
            "# Полные тексты книг не попадают в git (авторские права, публичный репозиторий).\n"
            "# Чтобы хранить их в git (только в ПРИВАТНОМ репозитории), удалите строку ниже.\n"
            "*/text/\n", encoding="utf-8")


def guess_title(text: str, fallback: str) -> str:
    for line in text.splitlines()[:60]:
        s = line.strip().lstrip("#").strip()
        if 3 < len(s) < 90 and not s.startswith("[[page") and re.search(r"[A-Za-zА-Яа-я]{3}", s):
            return s
    return fallback


# ------------------------------------------------------------------ commands

def cmd_import(a) -> None:
    src = Path(a.file).expanduser()
    if not src.is_file():
        sys.exit(f"Файл не найден: {src}")
    ensure_library()
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    for meta_file in LIBRARY.glob("*/book.json"):
        m = json.loads(meta_file.read_text(encoding="utf-8"))
        if m.get("sha256") == digest and not a.force:
            sys.exit(f"Эта книга уже в библиотеке: {m['slug']} ({m['title']}). --force чтобы переимпортировать.")
    try:
        text = extract(src)
    except ExtractionError as e:
        sys.exit(f"Ошибка извлечения: {e}")
    title = a.title or guess_title(text, src.stem)
    slug = safe_slug(a.slug or slugify(title if a.title else src.stem))
    book = LIBRARY / slug
    if book.exists() and not a.force:
        sys.exit(f"Книга с именем {slug!r} уже есть. Укажите другое --slug или --force.")
    if book.exists():
        shutil.rmtree(book / "text", ignore_errors=True)
    (book / "text").mkdir(parents=True, exist_ok=True)
    (book / "notes").mkdir(exist_ok=True)
    (book / "lenses").mkdir(exist_ok=True)

    (book / "text" / "full.txt").write_text(text, encoding="utf-8")
    chapters = split_chapters(text)
    toc = []
    for n, ch in enumerate(chapters, 1):
        fname = f"{n:02d}.txt"
        (book / "text" / fname).write_text(ch["text"] + "\n", encoding="utf-8")
        p1, p2 = find_pages(ch["text"])
        toc.append({"n": n, "title": ch["title"][:120], "file": f"text/{fname}",
                    "words": len(ch["text"].split()), "pages": [p1, p2] if p1 else None})
    words = len(text.split())
    meta = {
        "slug": slug, "title": title, "author": a.author or "", "tags": [t.strip() for t in (a.tags or "").split(",") if t.strip()],
        "source_file": src.name, "format": src.suffix.lower().lstrip("."), "sha256": digest,
        "words": words, "est_tokens": int(words * 1.4), "chapters": toc,
        "imported": dt.date.today().isoformat(), "notes_done": False,
    }
    save_meta(meta)
    (book / "toc.md").write_text(
        f"# {title}\n\n" + "\n".join(f"{c['n']:>2}. {c['title']} — {c['words']} слов" for c in toc) + "\n", encoding="utf-8")
    rebuild_index()
    print(json.dumps({"ok": True, "slug": slug, "title": title, "words": words, "est_tokens": meta["est_tokens"],
                      "chapters": len(toc), "dir": str(book),
                      "toc": [f"{c['n']}. {c['title']} ({c['words']} сл.)" for c in toc]}, ensure_ascii=False, indent=2))


def cmd_list(a) -> None:
    books = sorted(LIBRARY.glob("*/book.json")) if LIBRARY.exists() else []
    if not books:
        print(f"Библиотека пуста ({LIBRARY}). Добавить: books.py import <файл>")
        return
    for f in books:
        m = json.loads(f.read_text(encoding="utf-8"))
        lenses = sorted(p.stem for p in (f.parent / "lenses").glob("*.md"))
        state = "конспект готов" if m.get("notes_done") else "нужен конспект"
        print(f"{m['slug']:<30} {m['title'][:45]:<45} {m.get('author','')[:20]:<20} "
              f"{len(m['chapters']):>3} гл.  {state}  линзы: {', '.join(lenses) or '—'}")


def cmd_show(a) -> None:
    m = load_meta(a.slug)
    book = LIBRARY / m["slug"]
    print(f"# {m['title']}  ({m['slug']})\nАвтор: {m.get('author') or '—'}  Теги: {', '.join(m['tags']) or '—'}\n"
          f"Слов: {m['words']}  ~токенов: {m['est_tokens']}  Импорт: {m['imported']}\n")
    has_text = (book / "text").exists()
    for c in m["chapters"]:
        note = book / "notes" / f"{c['n']:02d}.md"
        print(f"{c['n']:>3}. {'✓' if note.exists() else '·'} {c['title']}  ({c['words']} сл.)")
    if not has_text:
        print("\n⚠ Текст книги отсутствует (не хранится в git). Для новых линз переимпортируйте файл.")


def cmd_status(a) -> None:
    m = load_meta(a.slug)
    book = LIBRARY / m["slug"]
    notes = {int(p.stem) for p in (book / "notes").glob("[0-9]*.md")}
    missing = [c["n"] for c in m["chapters"] if c["n"] not in notes]
    core = {name: (book / f).exists() for name, f in
            [("summary", "summary.md"), ("glossary", "glossary.md"), ("SKILL", "SKILL.md")]}
    lenses_ready = sorted(p.stem for p in (book / "lenses").glob("*.md"))
    available = sorted(p.stem for p in LENSES_DIR.glob("*.md") if not p.stem.startswith("_"))
    print(json.dumps({"slug": m["slug"], "chapters_total": len(m["chapters"]), "chapter_notes_missing": missing,
                      "core_files": core, "lenses_ready": lenses_ready, "lenses_available": available,
                      "text_present": (book / "text").exists()}, ensure_ascii=False, indent=2))
    if not missing and all(core.values()) and not m.get("notes_done"):
        m["notes_done"] = True
        save_meta(m)
        rebuild_index()


def cmd_chapter(a) -> None:
    m = load_meta(a.slug)
    for c in m["chapters"]:
        if c["n"] == a.n:
            p = LIBRARY / m["slug"] / c["file"]
            print(p if p.exists() else f"Текст главы отсутствует: {p}")
            return
    sys.exit(f"Нет главы {a.n}")


def cmd_search(a) -> None:
    if not LIBRARY.exists():
        sys.exit("Библиотека пуста")
    terms = [t.lower() for t in re.findall(r"\w{3,}", a.query)]
    if not terms:
        sys.exit("Пустой запрос")
    stems = [t[:max(4, len(t) - 2)] for t in terms]  # грубое отсечение окончаний (рус/англ)
    hits = []
    dirs = [LIBRARY / safe_slug(a.book)] if a.book else [d for d in LIBRARY.iterdir() if d.is_dir()]
    for d in dirs:
        files = sorted(d.glob("*.md")) + sorted(d.glob("notes/*.md")) + sorted(d.glob("lenses/*.md")) + sorted(d.glob("text/[0-9]*.txt"))
        for f in files:
            text = f.read_text(encoding="utf-8", errors="replace")
            low = text.lower()
            score = sum(low.count(s) for s in stems)
            if not score or not all(s in low for s in stems):
                continue
            weight = 3 if f.suffix == ".md" else 1  # конспекты важнее сырого текста
            i = low.find(stems[0])
            snippet = re.sub(r"\s+", " ", text[max(0, i - 120): i + 200])
            hits.append((score * weight, d.name, str(f.relative_to(LIBRARY)), snippet))
    hits.sort(reverse=True)
    for score, slug, path, snip in hits[: a.limit]:
        print(f"[{slug}] library/{path}  (score {score})\n    …{snip}…\n")
    if not hits:
        print("Ничего не найдено")


def cmd_make_skill(a) -> None:
    m = load_meta(a.slug)
    book = LIBRARY / m["slug"]
    if not (book / "SKILL.md").exists():
        sys.exit("Сначала нужен конспект (library/<slug>/SKILL.md). Попросите Claude: /book-skills notes " + m["slug"])
    target = repo_root() / ".claude" / "skills" / m["slug"]
    target.mkdir(parents=True, exist_ok=True)
    head = (book / "SKILL.md").read_text(encoding="utf-8").split("---")
    desc = next((l.split(":", 1)[1].strip() for l in head[1].splitlines() if l.startswith("description:")), m["title"]) if len(head) > 2 else m["title"]
    (target / "SKILL.md").write_text(
        f"---\nname: {m['slug']}\ndescription: {desc}\nargument-hint: \"[тема | chNN | ideas | skills | negotiation | <линза> | apply <ситуация> | quiz]\"\n---\n\n"
        f"Книга «{m['title']}». База знаний: `library/{m['slug']}/`.\n\n"
        f"Прочитай `library/{m['slug']}/SKILL.md` и действуй по нему. Режимы (линзы) — как в навыке `/book-skills`: "
        f"готовые лежат в `library/{m['slug']}/lenses/`, новые строй по шаблонам `.claude/skills/book-skills/lenses/`.\n",
        encoding="utf-8")
    print(f"Создан навык /{m['slug']} → {target.relative_to(repo_root())}. Появится в новой сессии.")


def write_chapters(meta: dict, chapters: list[dict]) -> list[dict]:
    book = LIBRARY / meta["slug"]
    for old in (book / "text").glob("[0-9]*.txt"):
        old.unlink()
    toc = []
    for n, ch in enumerate(chapters, 1):
        fname = f"{n:02d}.txt"
        (book / "text" / fname).write_text(ch["text"].strip() + "\n", encoding="utf-8")
        p1, p2 = find_pages(ch["text"])
        toc.append({"n": n, "title": ch["title"][:120], "file": f"text/{fname}",
                    "words": len(ch["text"].split()), "pages": [p1, p2] if p1 else None,
                    **({"part": ch["part"]} if ch.get("part") else {})})
    meta["chapters"] = toc
    save_meta(meta)
    (book / "toc.md").write_text(
        f"# {meta['title']}\n\n" + "\n".join(
            f"{c['n']:>2}. {c['title']} — {c['words']} слов" + (f" (с. {c['pages'][0]}–{c['pages'][1]})" if c["pages"] else "")
            for c in toc) + "\n", encoding="utf-8")
    return toc


def cmd_resplit(a) -> None:
    """Перерезает книгу на главы по оглавлению: строки «Название | стр» (# в начале — часть книги)."""
    meta = load_meta(a.slug)
    full = LIBRARY / meta["slug"] / "text" / "full.txt"
    if not full.exists():
        sys.exit("Нет text/full.txt — переимпортируйте книгу")
    text = full.read_text(encoding="utf-8")
    pages = re.split(r"\n?\[\[page (\d+)\]\]\n", text)
    if len(pages) < 3:
        sys.exit("В тексте нет маркеров страниц — resplit работает только для PDF")
    by_page = {int(pages[i]): pages[i + 1] for i in range(1, len(pages) - 1, 2)}
    last_page = max(by_page)
    entries, part = [], None
    for line in Path(a.toc).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            part = line.lstrip("#").strip()
            continue
        title, _, page = line.rpartition("|")
        entries.append({"title": title.strip(), "page": int(page) + a.offset, "part": part})
    entries.sort(key=lambda e: e["page"])
    chapters = []
    first = min(by_page)
    if entries and entries[0]["page"] > first:
        chapters.append({"title": "Начало (титул, выходные данные)", "start": first, "end": entries[0]["page"] - 1, "part": None})
    for e, nxt in zip(entries, entries[1:] + [None]):
        chapters.append({"title": e["title"], "start": e["page"], "end": (nxt["page"] - 1) if nxt else last_page, "part": e["part"]})
    for ch in chapters:
        ch["text"] = "".join(f"\n[[page {p}]]\n{by_page[p]}" for p in range(ch["start"], ch["end"] + 1) if p in by_page)
    toc = write_chapters(meta, chapters)
    rebuild_index()
    print(json.dumps({"ok": True, "chapters": len(toc),
                      "toc": [f"{c['n']}. {c['title']} ({c['words']} сл., с. {c['pages'][0] if c['pages'] else '?'})" for c in toc]},
                     ensure_ascii=False, indent=2))


def cmd_group(a) -> None:
    """Склеивает мелкие разделы (FB2/EPUB) в главы по шаблону заголовка."""
    meta = load_meta(a.slug)
    book = LIBRARY / meta["slug"]
    start, keep = re.compile(a.pattern), re.compile(a.keep) if a.keep else None
    groups: list[dict] = []
    for c in meta["chapters"]:
        path = book / c["file"]
        if not path.exists():
            sys.exit(f"Нет текста главы: {path}")
        text = path.read_text(encoding="utf-8")
        if not groups or start.search(c["title"]) or (keep and keep.search(c["title"])):
            groups.append({"title": c["title"], "text": text})
        elif keep and keep.search(groups[-1]["title"]):
            groups.append({"title": c["title"], "text": text})
        else:
            body = re.sub(r"^\s*#{1,3}\s*" + re.escape(c["title"].strip()) + r"\s*\n", "", text, count=1)
            groups[-1]["text"] += f"\n\n## {c['title']}\n\n" + body
    toc = write_chapters(meta, groups)
    rebuild_index()
    print(json.dumps({"ok": True, "chapters": len(toc),
                      "toc": [f"{c['n']}. {c['title']} ({c['words']} сл.)" for c in toc]}, ensure_ascii=False, indent=2))


def cmd_remove(a) -> None:
    m = load_meta(a.slug)
    if not a.yes:
        sys.exit(f"Удалить {m['title']} ({m['slug']}) вместе с конспектами? Повторите с --yes")
    shutil.rmtree(LIBRARY / m["slug"])
    skill = repo_root() / ".claude" / "skills" / m["slug"]
    if skill.exists():
        shutil.rmtree(skill)
    rebuild_index()
    print("Удалено:", m["slug"])


def rebuild_index() -> None:
    if not LIBRARY.exists():
        return
    rows = []
    for f in sorted(LIBRARY.glob("*/book.json")):
        m = json.loads(f.read_text(encoding="utf-8"))
        lenses = ", ".join(sorted(p.stem for p in (f.parent / "lenses").glob("*.md"))) or "—"
        rows.append(f"| `{m['slug']}` | {m['title']} | {m.get('author') or '—'} | {', '.join(m['tags']) or '—'} | "
                    f"{len(m['chapters'])} | {'✓' if m.get('notes_done') else '…'} | {lenses} |")
    (LIBRARY / "INDEX.md").write_text(
        "# Библиотека\n\nОбновляется автоматически (`books.py index`).\n\n"
        "| Книга | Название | Автор | Теги | Глав | Конспект | Линзы |\n|---|---|---|---|---|---|---|\n"
        + "\n".join(rows) + "\n", encoding="utf-8")


def main() -> None:
    p = argparse.ArgumentParser(description="Личная библиотека книг")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("import"); s.add_argument("file"); s.add_argument("--slug"); s.add_argument("--title")
    s.add_argument("--author"); s.add_argument("--tags"); s.add_argument("--force", action="store_true")
    s.set_defaults(f=cmd_import)
    sub.add_parser("list").set_defaults(f=cmd_list)
    s = sub.add_parser("show"); s.add_argument("slug"); s.set_defaults(f=cmd_show)
    s = sub.add_parser("status"); s.add_argument("slug"); s.set_defaults(f=cmd_status)
    s = sub.add_parser("chapter"); s.add_argument("slug"); s.add_argument("n", type=int); s.set_defaults(f=cmd_chapter)
    s = sub.add_parser("search"); s.add_argument("query"); s.add_argument("--book"); s.add_argument("--limit", type=int, default=10)
    s.set_defaults(f=cmd_search)
    s = sub.add_parser("make-skill"); s.add_argument("slug"); s.set_defaults(f=cmd_make_skill)
    s = sub.add_parser("remove"); s.add_argument("slug"); s.add_argument("--yes", action="store_true"); s.set_defaults(f=cmd_remove)
    s = sub.add_parser("resplit"); s.add_argument("slug"); s.add_argument("--toc", required=True)
    s.add_argument("--offset", type=int, default=0); s.set_defaults(f=cmd_resplit)
    s = sub.add_parser("group"); s.add_argument("slug"); s.add_argument("--pattern", required=True)
    s.add_argument("--keep"); s.set_defaults(f=cmd_group)
    sub.add_parser("index").set_defaults(f=lambda a: (rebuild_index(), print("INDEX.md обновлён")))
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
