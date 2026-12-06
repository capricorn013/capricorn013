"""Тесты: python3 -I -m unittest discover -s .claude/skills/book-skills/tests -v"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
from extractors import ExtractionError, extract, sanitize, split_chapters  # noqa: E402

PARA = ("Хороший переговорщик сначала слушает собеседника и задаёт открытые вопросы. "
        "Он называет эмоции другой стороны и не спешит с предложением. ") * 8


def chapters_text(n=3):
    return "\n\n".join(f"Глава {i}. Тема номер {i}\n\n{PARA}\n\n{PARA}" for i in range(1, n + 1))


def make_epub(path: Path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
        items = "".join(f'<item id="c{i}" href="Text/ch%20{i}.xhtml"/>' for i in (1, 2))
        spine = "".join(f'<itemref idref="c{i}"/>' for i in (1, 2))
        z.writestr("OEBPS/content.opf", f'<package xmlns="http://www.idpf.org/2007/opf"><manifest>{items}</manifest>'
                                        f'<spine>{spine}</spine></package>')
        for i in (1, 2):
            z.writestr(f"OEBPS/Text/ch {i}.xhtml",
                       f"<html><head><style>x{{}}</style></head><body><h1>Глава {i}</h1><p>{PARA}</p><p>{PARA}</p></body></html>")


def make_docx(path: Path):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    paras = ""
    for i in (1, 2):
        paras += f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Глава {i}</w:t></w:r></w:p>'
        paras += f"<w:p><w:r><w:t>{PARA}</w:t></w:r></w:p>" * 2
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f"<w:document {w}><w:body>{paras}</w:body></w:document>")


def make_fb2(path: Path):
    sections = "".join(f"<section><title><p>Глава {i}</p></title><p>{PARA}</p><p>{PARA}</p></section>" for i in (1, 2))
    path.write_text(f'<?xml version="1.0" encoding="utf-8"?><FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                    f'<body>{sections}</body><binary id="x">AAAA</binary></FictionBook>', encoding="utf-8")


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_formats(self):
        makers = {"b.epub": make_epub, "b.docx": make_docx, "b.fb2": make_fb2}
        for name, mk in makers.items():
            with self.subTest(name):
                p = self.tmp / name
                mk(p)
                text = extract(p)
                self.assertIn("переговорщик", text)
                self.assertIn("Глава 2", text)
                self.assertNotIn("x{}", text)
                self.assertEqual(len(split_chapters(text)), 2, name)

    def test_txt_cp1251(self):
        p = self.tmp / "b.txt"
        p.write_bytes(chapters_text().encode("cp1251"))
        chs = split_chapters(extract(p))
        self.assertEqual([c["title"] for c in chs], ["Глава 1. Тема номер 1", "Глава 2. Тема номер 2", "Глава 3. Тема номер 3"])

    def test_sanitize_hidden_chars(self):
        self.assertEqual(sanitize("a‮b​c\x07d"), "abcd\n")

    def test_too_short_and_unsupported(self):
        p = self.tmp / "s.txt"; p.write_text("мало слов")
        with self.assertRaises(ExtractionError):
            extract(p)
        with self.assertRaises(ExtractionError):
            extract(self.tmp / "x.exe")

    def test_fallback_chunks(self):
        chs = split_chapters(("слово " * 9000).strip())
        self.assertEqual(len(chs), 3)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        (self.repo / ".git").mkdir()

    def run_cli(self, *args, ok=True):
        env = {**os.environ, "BOOK_SKILLS_LIBRARY": str(self.repo / "library")}
        r = subprocess.run([sys.executable, "-I", str(SCRIPTS / "books.py"), *args],
                           cwd=self.repo, capture_output=True, text=True, env=env)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r

    def test_flow(self):
        book = self.repo / "Переговоры.txt"
        book.write_text(chapters_text(), encoding="utf-8")
        out = json.loads(self.run_cli("import", str(book), "--author", "Тест").stdout)
        self.assertEqual(out["slug"], "peregovory")
        self.assertEqual(out["chapters"], 3)
        lib = self.repo / "library"
        self.assertTrue((lib / "peregovory" / "text" / "02.txt").exists())
        self.assertIn("*/text/", (lib / ".gitignore").read_text())
        self.assertIn("peregovory", (lib / "INDEX.md").read_text())
        # повторный импорт того же файла запрещён
        self.assertNotEqual(self.run_cli("import", str(book), ok=False).returncode, 0)
        self.assertIn("peregovory", self.run_cli("list").stdout)
        self.assertIn("02.txt", self.run_cli("search", "открытые вопросы").stdout)
        st = json.loads(self.run_cli("status", "peregovory").stdout)
        self.assertEqual(st["chapter_notes_missing"], [1, 2, 3])
        self.assertIn("negotiation", st["lenses_available"])
        self.assertNotIn("_template", st["lenses_available"])
        # опасные имена отклоняются
        self.assertNotEqual(self.run_cli("show", "../etc", ok=False).returncode, 0)
        # make-skill без конспекта — отказ; с конспектом — создаёт навык
        self.assertNotEqual(self.run_cli("make-skill", "peregovory", ok=False).returncode, 0)
        (lib / "peregovory" / "SKILL.md").write_text("---\nname: peregovory\ndescription: Про переговоры\n---\n# x\n")
        self.run_cli("make-skill", "peregovory")
        skill = (self.repo / ".claude/skills/peregovory/SKILL.md").read_text()
        self.assertIn("description: Про переговоры", skill)
        self.run_cli("remove", "peregovory", "--yes")
        self.assertFalse((lib / "peregovory").exists())
        self.assertFalse((self.repo / ".claude/skills/peregovory").exists())


    def test_resplit(self):
        book = self.repo / "b.txt"
        book.write_text(chapters_text(), encoding="utf-8")
        self.run_cli("import", str(book), "--slug", "b")
        full = self.repo / "library/b/text/full.txt"
        full.write_text("".join(f"\n[[page {p}]]\nстраница {p} " + PARA for p in range(1, 9)), encoding="utf-8")
        toc = self.repo / "toc.txt"
        toc.write_text("# Часть 1\nПервая | 2\nВторая | 5\n", encoding="utf-8")
        out = json.loads(self.run_cli("resplit", "b", "--toc", str(toc), "--offset", "1").stdout)
        self.assertEqual(out["chapters"], 3)  # начало + 2 главы
        meta = json.loads((self.repo / "library/b/book.json").read_text())
        self.assertEqual([c["pages"] for c in meta["chapters"]], [[1, 2], [3, 5], [6, 8]])
        self.assertEqual(meta["chapters"][1]["part"], "Часть 1")
        self.assertFalse((self.repo / "library/b/text/04.txt").exists())

    def test_group(self):
        sections = ["Аннотация", "Глава 1 Первая", "Подраздел А", "Глава 2 Вторая", "Подраздел Б", "Приложение"]
        book = self.repo / "g.txt"
        book.write_text("\n\n".join(f"# {t}\n\n{PARA}" for t in sections), encoding="utf-8")
        self.run_cli("import", str(book), "--slug", "g")
        out = json.loads(self.run_cli("group", "g", "--pattern", r"^Глава \d+", "--keep", "^Приложение").stdout)
        self.assertEqual(out["chapters"], 4)
        meta = json.loads((self.repo / "library/g/book.json").read_text())
        self.assertEqual([c["title"] for c in meta["chapters"]], ["Аннотация", "Глава 1 Первая", "Глава 2 Вторая", "Приложение"])
        merged = (self.repo / "library/g/text/02.txt").read_text()
        self.assertEqual(merged.count("Подраздел А"), 1)


if __name__ == "__main__":
    unittest.main()
