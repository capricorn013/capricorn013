#!/usr/bin/env python3
"""Список байеров Dyson (KZ / KG / UZ / RU). Только стандартная библиотека.

  leads.py check   <находки.csv>
  leads.py merge   <находки.csv> [--master dyson-buyers/leads.csv] [--today ГГГГ-ММ-ДД]
  leads.py summary [--master dyson-buyers/leads.csv] [--today ГГГГ-ММ-ДД] [-o out.md]
  leads.py postdate <ссылка> [<ссылка> ...]   дата поста по ссылке на TikTok-видео или Instagram-пост/рилс
  leads.py html    [--master dyson-buyers/leads.csv] [--today ГГГГ-ММ-ДД] [-o dyson-buyers/leads.html]
                   страница-список с кнопками «Открыть в Instagram/Telegram/TikTok»
  leads.py marks   <выгрузка.json> [--master ...]   перенести отметки со страницы (написал / прочитал / ответил / отказ)
                   в колонку status; выгрузка — документы коллекции marks (JSON-массив или по объекту в строке)

merge добавляет новых байеров и обновляет найденных повторно, но НЕ трогает
колонки status и notes — их ведёт пользователь.
"""
import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import sys

COLUMNS = [
    "key", "platform", "handle", "url", "country", "city", "title", "contact",
    "followers", "last_post", "models", "sample_prices", "origin", "signals",
    "source", "score", "first_seen", "last_checked", "status", "notes",
]
FIND_REQUIRED = ["platform", "handle", "url", "country"]
PLATFORMS = {"telegram", "instagram", "tiktok", "other"}
COUNTRIES = {"KZ": "Казахстан", "KG": "Кыргызстан", "UZ": "Узбекистан", "RU": "Россия"}
USER_COLUMNS = ("status", "notes")
FAKE_WORDS = ("копия", "реплик", "1:1", "люкс-коп", "replica", "аналог")
USED_WORDS = ("б/у", "бу,", "состояние идеальное", "подержан")
DEFAULT_MASTER = "dyson-buyers/leads.csv"


def norm_handle(handle):
    h = handle.strip().lower()
    h = re.sub(r"^https?://", "", h)
    h = re.sub(r"^(www\.)?(t\.me/(s/)?|instagram\.com/|tiktok\.com/)", "", h)
    h = h.split("?")[0].strip("/").lstrip("@")
    return h.split("/")[0]


def key_of(row):
    return f"{row['platform'].strip().lower()}:{norm_handle(row['handle'])}"


def parse_date(text):
    try:
        return dt.date.fromisoformat(text.strip()[:10])
    except (ValueError, AttributeError):
        return None


def followers(text):
    t = (text or "").lower().replace(" ", "").replace(",", ".")
    m = re.match(r"([\d.]+)(k|к|тыс)?", t)
    if not m or m.group(1) in ("", "."):
        return 0
    n = float(m.group(1))
    return int(n * 1000) if m.group(2) else int(n)


def score(row, today):
    """0–5: свежесть постов, Dyson, контакт, цены, аудитория. Минус за признаки подделок."""
    s = 0
    last = parse_date(row.get("last_post", ""))
    if last and (today - last).days <= 30:
        s += 2
    elif last and (today - last).days <= 90:
        s += 1
    if row.get("models"):
        s += 1
    if row.get("contact"):
        s += 1
    if row.get("sample_prices"):
        s += 0.5
    if followers(row.get("followers")) >= 1000:
        s += 0.5
    text = " ".join(row.get(c, "") for c in ("signals", "notes", "title")).lower()
    if any(w in text for w in FAKE_WORDS):
        s = 0
    elif any(w in text for w in USED_WORDS):
        s = min(s, 1)
    return str(int(min(s, 5)))


IG_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
IG_EPOCH_MS = 1314220021721


def post_date(url):
    """Дата публикации из ссылки: в id видео TikTok и в коде поста Instagram зашито время."""
    m = re.search(r"tiktok\.com/@[^/]+/(?:video|photo)/(\d{15,})", url)
    if m:
        return dt.datetime.fromtimestamp(int(m.group(1)) >> 32, dt.timezone.utc).date()
    m = re.search(r"instagram\.com/(?:[^/]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]{10,12})", url)
    if m:
        media_id = 0
        for ch in m.group(1):
            media_id = media_id * 64 + IG_ALPHABET.index(ch)
        return dt.datetime.fromtimestamp(((media_id >> 23) + IG_EPOCH_MS) / 1000, dt.timezone.utc).date()
    return None


def load(path):
    p = pathlib.Path(path)
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8-sig") as fh:
        return [{k: (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(fh)]


def save(path, rows):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows.sort(key=lambda r: (r["country"], -int(r.get("score") or 0), r["key"]))
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def check(rows):
    problems, seen = [], set()
    for i, r in enumerate(rows, start=2):
        where = f"строка {i} ({r.get('handle')})"
        for c in FIND_REQUIRED:
            if not r.get(c):
                problems.append(f"{where}: пусто в «{c}»")
        if r.get("platform", "").lower() not in PLATFORMS:
            problems.append(f"{where}: platform — одно из {', '.join(sorted(PLATFORMS))}")
        if r.get("country") and r["country"] not in COUNTRIES:
            problems.append(f"{where}: country — KZ, KG, UZ или RU")
        if r.get("last_post") and not parse_date(r["last_post"]):
            problems.append(f"{where}: last_post не в формате ГГГГ-ММ-ДД")
        if r.get("url") and not r["url"].startswith("http"):
            problems.append(f"{where}: url должен начинаться с http")
        if r.get("handle"):
            k = key_of(r)
            if k in seen:
                problems.append(f"{where}: дубль {k}")
            seen.add(k)
    return problems


def merge(found, master_rows, today):
    by_key = {r["key"]: r for r in master_rows}
    added, updated = [], []
    for f in found:
        k = key_of(f)
        f = {**f, "key": k, "platform": f["platform"].lower()}
        if k in by_key:
            m = by_key[k]
            for c in COLUMNS:
                if c in USER_COLUMNS or c in ("key", "first_seen"):
                    continue
                if f.get(c):
                    m[c] = f[c]
            m["last_checked"] = today.isoformat()
            m["score"] = score(m, today)
            updated.append(m)
        else:
            f.setdefault("status", "")
            f["status"] = f.get("status") or "новый"
            f["first_seen"] = today.isoformat()
            f["last_checked"] = today.isoformat()
            f["score"] = score(f, today)
            by_key[k] = f
            added.append(f)
    return list(by_key.values()), added, updated


def cell(text):
    return (text or "").replace("|", "/").replace("\n", " ")


def summary(rows, today):
    out = [f"# Байеры Dyson — список на {today.isoformat()}\n"]
    out.append("Score 0–5: свежие посты (+2), продаёт Dyson (+1), есть контакт (+1), цены и аудитория (+0,5 / +0,5). Признаки подделок — 0, б/у — не выше 1. «Посл. пост: —» значит дату не удалось увидеть без входа, проверьте вручную.\n")
    for cc, name in COUNTRIES.items():
        rs = [r for r in rows if r["country"] == cc]
        new = sum(1 for r in rs if r.get("first_seen") == today.isoformat())
        hot = sum(1 for r in rs if int(r.get("score") or 0) >= 4)
        out.append(f"- **{name}**: {len(rs)} байеров, новых сегодня {new}, сильных (score ≥ 4) {hot}")
    out.append("")
    for cc, name in COUNTRIES.items():
        rs = sorted((r for r in rows if r["country"] == cc), key=lambda r: -int(r.get("score") or 0))
        out.append(f"## {name}\n")
        if not rs:
            out.append("Пока никого.\n")
            continue
        out.append("| Score | Площадка | Байер | Город | Контакт | Подписчики | Посл. пост | Модели / цены | Откуда | Статус |")
        out.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in rs:
            mp = "; ".join(x for x in (r.get("models"), r.get("sample_prices")) if x)
            name_cell = f"[{r['handle']}]({r['url']})" + (f" — {cell(r['title'])}" if r.get("title") else "")
            out.append(
                f"| {r.get('score') or 0} | {r['platform']} | {name_cell} | {cell(r.get('city')) or '—'} | "
                f"{cell(r.get('contact')) or '—'} | {r.get('followers') or '—'} | {r.get('last_post') or '—'} | "
                f"{cell(mp) or '—'} | {cell(r.get('origin')) or '—'} | {cell(r.get('status')) or '—'} |"
            )
            out.append(f"|  |  | ↳ {cell(r.get('signals'))} |  |  |  |  |  |  |  |")
        out.append("")
    stale = [r for r in rows if (d := parse_date(r.get("last_post", ""))) and (today - d).days > 90]
    if stale:
        out.append("## Неактивные (нет постов > 90 дней)\n")
        out.append(", ".join(r["handle"] for r in stale) + "\n")
    return "\n".join(out)


TEMPLATE = pathlib.Path(__file__).resolve().parent.parent / "templates" / "leads.html"
HTML_FIELDS = ("key", "platform", "handle", "url", "country", "city", "title", "contact", "followers",
               "last_post", "models", "sample_prices", "signals", "score", "status", "notes")


def html_page(rows, today):
    data = {"today": today.isoformat(), "rows": [{k: r.get(k, "") for k in HTML_FIELDS} for r in rows]}
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/", payload)


MARK_STATUSES = {"": "новый", "написал": "написал", "прочитал": "прочитал", "ответил": "ответил", "отказ": "отказ"}


def read_marks(text):
    """Документы marks со страницы: JSON-массив или по JSON-объекту в строке; поля key, status, at (или внутри data)."""
    text = text.strip()
    try:
        items = json.loads(text)
        items = items if isinstance(items, list) else [items]
    except ValueError:
        items = []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    items.append(json.loads(line))
                except ValueError:
                    pass
    out = {}
    for it in items:
        d = it.get("data", it) if isinstance(it, dict) else {}
        if isinstance(d, dict) and isinstance(d.get("key"), str) and d.get("status", "") in MARK_STATUSES:
            out[d["key"]] = (MARK_STATUSES[d.get("status", "")], str(d.get("at", "")))
    return out


def apply_marks(rows, marks):
    changed = 0
    for r in rows:
        m = marks.get(r["key"])
        if m and r.get("status") != m[0]:
            r["status"] = m[0]
            changed += 1
    return changed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("csv")
    m = sub.add_parser("merge")
    m.add_argument("csv")
    pd = sub.add_parser("postdate")
    pd.add_argument("urls", nargs="+")
    s = sub.add_parser("summary")
    s.add_argument("-o", "--out")
    mk = sub.add_parser("marks")
    mk.add_argument("json")
    mk.add_argument("--master", default=DEFAULT_MASTER)
    h = sub.add_parser("html")
    h.add_argument("-o", "--out", default="dyson-buyers/leads.html")
    for p in (m, s, h):
        p.add_argument("--master", default=DEFAULT_MASTER)
        p.add_argument("--today", default=dt.date.today().isoformat())
    args = ap.parse_args()

    if args.cmd == "postdate":
        for u in args.urls:
            d = post_date(u)
            print(f"{d.isoformat() if d else 'не распознано'}\t{u}")
        return

    if args.cmd == "marks":
        rows = load(args.master)
        marks = read_marks(pathlib.Path(args.json).read_text(encoding="utf-8"))
        n = apply_marks(rows, marks)
        save(args.master, rows)
        print(f"отметок в выгрузке: {len(marks)}, изменено статусов: {n} → {args.master}")
        return

    if args.cmd == "check":
        rows = load(args.csv)
        problems = check(rows)
        print(f"строк: {len(rows)}, замечаний: {len(problems)}")
        for p in problems:
            print("-", p)
        sys.exit(1 if problems else 0)

    today = dt.date.fromisoformat(args.today)
    if args.cmd == "merge":
        found = load(args.csv)
        problems = check(found)
        if problems:
            print("Сначала исправь находки (leads.py check):")
            for p in problems:
                print("-", p)
            sys.exit(1)
        rows, added, updated = merge(found, load(args.master), today)
        save(args.master, rows)
        print(f"добавлено: {len(added)}, обновлено: {len(updated)}, всего в списке: {len(rows)} → {args.master}")
        return

    if args.cmd == "html":
        pathlib.Path(args.out).write_text(html_page(load(args.master), today), encoding="utf-8")
        print(f"сохранено: {args.out}")
        return

    text = summary(load(args.master), today)
    if args.out:
        pathlib.Path(args.out).write_text(text, encoding="utf-8")
        print(f"сохранено: {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
