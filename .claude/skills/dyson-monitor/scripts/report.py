#!/usr/bin/env python3
"""Проверка и сводка цен Dyson (Казахстан / Кыргызстан / Узбекистан).

Только стандартная библиотека Python.

  report.py check   <файл.csv>
  report.py summary <файл.csv> [--prev <старый.csv>] [--kzt <курс>] [--kgs <курс>] [--uzs <курс>] [-o out.md]

--kzt / --kgs / --uzs — сколько тенге / сомов / сумов за 1 USD. Если не указаны, берутся из
строк CSV с retailer = "_rate" (см. SKILL.md), иначе пересчёт в $ пропускается.
Если --prev не указан, ищется предыдущий CSV в той же папке (по имени-дате).
"""
import argparse
import csv
import pathlib
import sys

COLUMNS = [
    "date", "country", "retailer", "url", "category", "model_key",
    "product_name", "variant", "price", "old_price", "currency",
    "promo", "promo_until", "in_stock", "source", "notes",
]
REQUIRED = ["date", "country", "retailer", "model_key", "price", "currency"]
CURRENCY = {"KZ": "KZT", "KG": "KGS", "UZ": "UZS"}
COUNTRY_NAME = {"KZ": "Казахстан", "KG": "Кыргызстан", "UZ": "Узбекистан"}


def num(value):
    """'409 990 ₸' -> 409990.0; пусто -> None."""
    if value is None:
        return None
    cleaned = "".join(ch for ch in str(value).replace(",", ".") if ch.isdigit() or ch == ".")
    if not cleaned or cleaned == ".":
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def load(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            sys.exit(f"{path}: нет колонок {', '.join(missing)}")
        rows = []
        for row in reader:
            row = {k: (v or "").strip() for k, v in row.items() if k}
            row["_price"] = num(row.get("price"))
            row["_old"] = num(row.get("old_price"))
            rows.append(row)
    return rows


def split_rates(rows):
    rates, items = {}, []
    for r in rows:
        if r.get("retailer") == "_rate":
            if r["_price"]:
                rates[r.get("currency", "").upper()] = r["_price"]
        else:
            items.append(r)
    return rates, items


def check(rows):
    problems = []
    seen = set()
    for i, r in enumerate(rows, start=2):
        if r.get("retailer") == "_rate":
            continue
        where = f"строка {i} ({r.get('retailer')} / {r.get('model_key')})"
        for c in REQUIRED:
            if c == "price" and not r.get(c) and r.get("promo"):
                continue  # акция без цены (например, баннер «выгода до …») допустима
            if not r.get(c):
                problems.append(f"{where}: пусто в «{c}»")
        if r.get("country") not in CURRENCY:
            problems.append(f"{where}: country должна быть KZ, KG или UZ")
        elif r.get("currency") and r["currency"].upper() != CURRENCY[r["country"]]:
            problems.append(f"{where}: валюта {r['currency']} не совпадает со страной {r['country']}")
        if r.get("price") and r["_price"] is None:
            problems.append(f"{where}: цена не число: {r['price']}")
        if r["_price"] and r["_old"] and r["_old"] < r["_price"]:
            problems.append(f"{where}: старая цена меньше новой")
        if r["_price"] and r["_old"] and r["_old"] > r["_price"] * 3:
            problems.append(f"{where}: скидка больше 66% — проверь, не ошибка ли")
        name = (r.get("product_name", "") + " " + r.get("notes", "")).lower()
        if any(w in name for w in ("copy", "копия", "реплик", "аналог", "1:1")):
            problems.append(f"{where}: похоже на подделку («{r.get('product_name')}») — не записывай такие строки")
        if not r.get("url"):
            problems.append(f"{where}: нет ссылки (url) — цену нельзя проверить")
        key = (r.get("country"), r.get("retailer"), r.get("model_key"), r.get("variant"), r.get("product_name"))
        if key in seen:
            problems.append(f"{where}: дубль")
        seen.add(key)
    return problems


def fmt(value, currency=""):
    if value is None:
        return "—"
    text = f"{value:,.0f}".replace(",", " ")
    sign = {"KZT": " ₸", "KGS": " сом", "UZS": " сум", "USD": " $"}.get(currency.upper(), "")
    return text + sign


def discount(r):
    if r["_price"] and r["_old"] and r["_old"] > r["_price"]:
        return round((1 - r["_price"] / r["_old"]) * 100)
    return None


def in_stock(r):
    return r.get("in_stock", "").lower() not in ("нет", "no", "false", "0", "под заказ")


def best_by_model(items):
    best = {}
    for r in items:
        if not r["_price"] or not in_stock(r):
            continue
        key = (r["country"], r["model_key"])
        if key not in best or r["_price"] < best[key]["_price"]:
            best[key] = r
    return best


def row_key(r):
    return (r.get("country"), r.get("retailer"), r.get("model_key"), r.get("variant"))


def find_prev(path):
    path = pathlib.Path(path)
    older = sorted(p for p in path.parent.glob("*.csv") if p.name < path.name)
    return older[-1] if older else None


def changes(items, prev_items):
    old = {row_key(r): r for r in prev_items}
    new = {row_key(r): r for r in items}
    down, up, promo_new, appeared, gone = [], [], [], [], []
    for k, r in new.items():
        p = old.get(k)
        if not p:
            appeared.append(r)
            continue
        if r["_price"] and p["_price"] and r["_price"] != p["_price"]:
            (down if r["_price"] < p["_price"] else up).append((r, p))
        if r.get("promo") and r.get("promo") != p.get("promo"):
            promo_new.append(r)
    for k, p in old.items():
        if k not in new:
            gone.append(p)
    return down, up, promo_new, appeared, gone


def summary(items, rates, prev_items, prev_name):
    out = []
    dates = sorted({r["date"] for r in items if r.get("date")})
    out.append(f"# Цены и акции Dyson — {', '.join(dates) or 'без даты'}\n")
    for cc in CURRENCY:
        n = sum(1 for r in items if r["country"] == cc)
        shops = len({r["retailer"] for r in items if r["country"] == cc})
        out.append(f"- {COUNTRY_NAME[cc]}: {n} предложений, {shops} магазинов")
    if rates:
        out.append("- Курс: " + ", ".join(f"1 $ = {v:g} {k}" for k, v in sorted(rates.items())))
    out.append("")

    # 1. Акции
    promos = [r for r in items if r.get("promo") or discount(r)]
    out.append("## Акции и скидки\n")
    if promos:
        out.append("| Страна | Магазин | Модель | Цена | Было | Скидка | Акция | До |")
        out.append("|---|---|---|---|---|---|---|---|")
        promos.sort(key=lambda r: (r["country"], -(discount(r) or 0)))
        for r in promos:
            d = discount(r)
            out.append(
                f"| {r['country']} | {r['retailer']} | {r['model_key']} {r.get('variant', '')} | "
                f"{fmt(r['_price'], r['currency'])} | {fmt(r['_old'], r['currency'])} | "
                f"{str(d) + '%' if d else '—'} | {r.get('promo') or '—'} | {r.get('promo_until') or '—'} |"
            )
    else:
        out.append("Акций не найдено.")
    out.append("")

    # 2. Лучшая цена по модели + сравнение стран в $
    best = best_by_model(items)
    models = sorted({m for _, m in best})
    out.append("## Лучшая цена по модели (в наличии)\n")
    out.append("Цена в местной валюте, в скобках — в долларах по курсу Нацбанка; ниже — магазин.\n")
    out.append("| Модель | " + " | ".join(COUNTRY_NAME.values()) + " | Где дешевле всего |")
    out.append("|---|" + "---|" * len(COUNTRY_NAME) + "---|")
    for m in models:
        cells, usd = [], {}
        for cc, cur in CURRENCY.items():
            r = best.get((cc, m))
            if not r:
                cells.append("—")
                continue
            u = r["_price"] / rates[cur] if rates.get(cur) else None
            if u:
                usd[cc] = u
            cells.append(f"{fmt(r['_price'], cur)}" + (f" ({fmt(u, 'USD')})" if u else "") + f"<br>{r['retailer']}")
        cheaper = "—"
        if len(usd) >= 2:
            lo = min(usd, key=usd.get)
            hi = max(usd, key=usd.get)
            diff = (1 - usd[lo] / usd[hi]) * 100
            cheaper = f"**{lo}**, на {diff:.0f}% дешевле, чем в {hi}"
        out.append(f"| {m} | " + " | ".join(cells) + f" | {cheaper} |")
    out.append("")

    # 3. Изменения
    out.append("## Что изменилось с прошлого раза\n")
    if prev_items is None:
        out.append("Это первый сбор — сравнивать не с чем.")
    else:
        down, up, promo_new, appeared, gone = changes(items, prev_items)
        out.append(f"Сравнение с `{prev_name}`.\n")
        if down:
            out.append("**Подешевело:**")
            for r, p in sorted(down, key=lambda x: x[0]["_price"] / x[1]["_price"]):
                pct = (1 - r["_price"] / p["_price"]) * 100
                out.append(f"- {r['country']} · {r['retailer']} · {r['model_key']} {r.get('variant', '')}: "
                           f"{fmt(p['_price'], r['currency'])} → {fmt(r['_price'], r['currency'])} (−{pct:.0f}%)")
        if up:
            out.append("\n**Подорожало:**")
            for r, p in up:
                pct = (r["_price"] / p["_price"] - 1) * 100
                out.append(f"- {r['country']} · {r['retailer']} · {r['model_key']} {r.get('variant', '')}: "
                           f"{fmt(p['_price'], r['currency'])} → {fmt(r['_price'], r['currency'])} (+{pct:.0f}%)")
        if promo_new:
            out.append("\n**Новые акции:**")
            for r in promo_new:
                out.append(f"- {r['country']} · {r['retailer']} · {r['model_key']}: {r['promo']}")
        if appeared:
            out.append(f"\n**Новые предложения:** {len(appeared)}")
        if gone:
            out.append(f"\n**Пропали из продажи / не найдены:** " +
                       ", ".join(sorted({f"{p['retailer']} {p['model_key']}" for p in gone})))
        if not any([down, up, promo_new, appeared, gone]):
            out.append("Без изменений.")
    out.append("")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("csv")
    s = sub.add_parser("summary")
    s.add_argument("csv")
    s.add_argument("--prev")
    s.add_argument("--kzt", type=float, help="тенге за 1 USD")
    s.add_argument("--kgs", type=float, help="сомов за 1 USD")
    s.add_argument("--uzs", type=float, help="сумов за 1 USD")
    s.add_argument("-o", "--out")
    args = ap.parse_args()

    rows = load(args.csv)
    if args.cmd == "check":
        problems = check(rows)
        _, items = split_rates(rows)
        print(f"строк: {len(items)}, замечаний: {len(problems)}")
        for p in problems:
            print("-", p)
        sys.exit(1 if problems else 0)

    rates, items = split_rates(rows)
    if args.kzt:
        rates["KZT"] = args.kzt
    if args.kgs:
        rates["KGS"] = args.kgs
    if args.uzs:
        rates["UZS"] = args.uzs
    prev_path = args.prev or find_prev(args.csv)
    prev_items = split_rates(load(prev_path))[1] if prev_path else None
    text = summary(items, rates, prev_items, pathlib.Path(prev_path).name if prev_path else None)
    if args.out:
        pathlib.Path(args.out).write_text(text, encoding="utf-8")
        print(f"сохранено: {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
