#!/usr/bin/env python3
"""Проверка report.py на двух маленьких сборах: python3 -I tests/test_report.py"""
import pathlib
import subprocess
import sys
import tempfile

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "report.py"
HEAD = "date,country,retailer,url,category,model_key,product_name,variant,price,old_price,currency,promo,promo_until,in_stock,source,notes\n"
RATES = ("{d},,_rate,https://x,,_rate,,,450,,KZT,,,,сайт,\n"
         "{d},,_rate,https://y,,_rate,,,90,,KGS,,,,сайт,\n"
         "{d},,_rate,https://z,,_rate,,,12000,,UZS,,,,сайт,\n")
OLD = HEAD + RATES.format(d="2026-12-01") + (
    "2026-12-01,KZ,Kaspi,https://a,hair,Airwrap i.d.,HS08,red,300000,,KZT,,,да,сайт,\n"
    "2026-12-01,KG,Login.kg,https://b,hair,Airwrap i.d.,HS08,AS,45000,,KGS,,,да,сайт,\n"
    "2026-12-01,KZ,Technodom,https://c,vacuum,V8,SV25,,250000,,KZT,,,да,сайт,\n")
NEW = HEAD + RATES.format(d="2026-12-07") + (
    "2026-12-07,KZ,Kaspi,https://a,hair,Airwrap i.d.,HS08,red,270000,300000,KZT,скидка 10%,2026-12-31,да,сайт,\n"
    "2026-12-07,KG,Login.kg,https://b,hair,Airwrap i.d.,HS08,AS,47000,,KGS,,,да,сайт,\n"
    "2026-12-07,UZ,Asaxiy,https://e,hair,Airwrap i.d.,HS08,Kazan,6600000,,UZS,,,да,сайт,\n"
    "2026-12-07,KZ,Mechta,https://d,hair,Airwrap i.d.,баннер,,,,KZT,выгода до 60 000 ₸,2026-12-31,да,поиск,\n")
BAD = HEAD + ("2026-12-07,KZ,X,,hair,V8,,,100 000,500000,KGS,,,да,сайт,\n"
              "2026-12-07,UZ,Asaxiy,https://f,hair,Airwrap i.d.,Фен-стайлер Dyson 5 в 1 lux copy,,239000,,UZS,,,да,сайт,\n")


def run(*args):
    return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True)


with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    (d / "2026-12-01.csv").write_text(OLD, encoding="utf-8")
    (d / "2026-12-07.csv").write_text(NEW, encoding="utf-8")
    (d / "bad.csv").write_text(BAD, encoding="utf-8")

    r = run("check", str(d / "2026-12-07.csv"))
    assert r.returncode == 0, r.stdout

    r = run("check", str(d / "bad.csv"))
    assert r.returncode == 1
    for needle in ("валюта KGS", "нет ссылки", "скидка больше 66%", "похоже на подделку"):
        assert needle in r.stdout, (needle, r.stdout)

    r = run("summary", str(d / "2026-12-07.csv"))
    out = r.stdout
    assert r.returncode == 0, r.stderr
    assert "Сравнение с `2026-12-01.csv`" in out, out          # нашёл прошлый сбор сам
    assert "300 000 ₸ → 270 000 ₸ (−10%)" in out, out         # подешевело
    assert "45 000 сом → 47 000 сом (+4%)" in out, out        # подорожало
    assert "выгода до 60 000 ₸" in out                        # акция без цены
    assert "Technodom V8" in out                              # пропал из продажи
    row = ("| Airwrap i.d. | 270 000 ₸ (600 $)<br>Kaspi | 47 000 сом (522 $)<br>Login.kg | "
           "6 600 000 сум (550 $)<br>Asaxiy | **KG**, на 13% дешевле, чем в KZ |")
    assert row in out, out
    assert "Узбекистан: 1 предложений" in out
print("OK")
