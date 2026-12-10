#!/usr/bin/env python3
"""Проверка leads.py: python3 -I tests/test_leads.py"""
import csv
import pathlib
import subprocess
import sys
import tempfile

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "leads.py"
HEAD = "platform,handle,url,country,city,title,contact,followers,last_post,models,sample_prices,origin,signals,source\n"


def run(*args):
    return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    master = d / "leads.csv"
    (d / "f1.csv").write_text(HEAD +
        "instagram,@Good_Buyer,https://www.instagram.com/good_buyer/,KZ,Алматы,Байер | Dyson,Direct,12K,2026-12-01,Airwrap,Airwrap — 280 000 ₸,Корея,оригинал,поиск\n"
        "telegram,fakeshop,https://t.me/s/fakeshop,UZ,Ташкент,,@x,,2026-12-01,Airwrap,,,люкс-копия 1:1,сайт\n"
        "tiktok,@old,https://www.tiktok.com/@old,KG,Бишкек,,,,2026-01-01,Dyson,,,,поиск\n", encoding="utf-8")
    r = run("merge", str(d / "f1.csv"), "--master", str(master), "--today", "2026-12-07")
    assert "добавлено: 3" in r.stdout, r.stdout + r.stderr

    # пользователь отметил статус — повторный merge не должен его стереть
    rows = list(csv.DictReader(open(master, encoding="utf-8")))
    for row in rows:
        if row["key"] == "instagram:good_buyer":
            row["status"], row["notes"] = "написал", "ждём ответ"
    with open(master, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)

    (d / "f2.csv").write_text(HEAD +
        "instagram,good_buyer,https://instagram.com/good_buyer,KZ,Алматы,,Direct,15K,2026-12-06,Airwrap,,,,поиск\n"
        "instagram,@new_one,https://www.instagram.com/new_one/,UZ,Ташкент,,,,,Dyson,,,состояние идеальное,поиск\n", encoding="utf-8")
    r = run("merge", str(d / "f2.csv"), "--master", str(master), "--today", "2026-12-08")
    assert "добавлено: 1, обновлено: 1, всего в списке: 4" in r.stdout, r.stdout

    by = {r["key"]: r for r in csv.DictReader(open(master, encoding="utf-8"))}
    g = by["instagram:good_buyer"]
    assert g["status"] == "написал" and g["notes"] == "ждём ответ"        # пометки пользователя сохранены
    assert g["followers"] == "15K" and g["last_post"] == "2026-12-06"     # данные обновлены
    assert g["first_seen"] == "2026-12-07" and g["score"] == "5"
    assert by["telegram:fakeshop"]["score"] == "0"                        # подделка
    assert by["tiktok:old"]["score"] == "1"                               # давно не постит, нет контакта
    assert int(by["instagram:new_one"]["score"]) <= 1                    # б/у

    r = run("check", str(d / "f1.csv"))
    assert r.returncode == 0
    (d / "bad.csv").write_text(HEAD + "vk,x,x.com,TR,,,,,7.12.2026,,,,,\n", encoding="utf-8")
    r = run("check", str(d / "bad.csv"))
    assert r.returncode == 1 and "KZ, KG, UZ или RU" in r.stdout and "ГГГГ-ММ-ДД" in r.stdout

    r = run("summary", "--master", str(master), "--today", "2026-12-08")
    assert "Байер / Dyson" in r.stdout                                    # «|» не ломает таблицу
    assert "Неактивные" in r.stdout and "@old" in r.stdout

    r = run("postdate", "https://www.tiktok.com/@a/video/7557726052324265234", "https://www.instagram.com/p/DgIf9_GIimw/")
    assert "2025-10-05" in r.stdout and "2026-11-24" in r.stdout, r.stdout
    # отметки со страницы → колонка status
    (d / "marks.json").write_text('{"id":"x","data":{"key":"instagram:good_buyer","status":"прочитал","at":"2026-12-10 12:00"}}\n'
                                  '{"id":"y","data":{"key":"telegram:fakeshop","status":"","at":"2026-12-10"}}\n', encoding="utf-8")
    r = run("marks", str(d / "marks.json"), "--master", str(master))
    assert r.returncode == 0, r.stdout + r.stderr
    by = {r["key"]: r for r in csv.DictReader(open(master, encoding="utf-8"))}
    assert by["instagram:good_buyer"]["status"] == "прочитал" and by["telegram:fakeshop"]["status"] == "новый"
    assert by["instagram:good_buyer"]["notes"] == "ждём ответ"

print("OK")
