"""Mały generator PDF z polskimi znakami. Bez dodatkowych bibliotek; czcionka DejaVu Sans jest w dodatku."""

from __future__ import annotations

import json
import zlib
from functools import lru_cache
from pathlib import Path
from typing import Any

WIDTH, HEIGHT, MARGIN = 595, 842, 48
FONTS = Path(__file__).with_name("fonts")


@lru_cache(maxsize=2)
def _font(name: str) -> tuple[bytes, dict[str, Any]]:
    return (FONTS / f"{name}.ttf").read_bytes(), json.loads((FONTS / f"{name}.json").read_text(encoding="utf-8"))


class Document:
    """Strony A4 pisane od góry do dołu."""

    def __init__(self, title: str) -> None:
        self.title = title
        self.pages: list[list[str]] = []
        self.y = 0.0
        self.new_page()

    def new_page(self) -> None:
        self.pages.append([])
        self.y = HEIGHT - MARGIN

    def room(self, height: float) -> bool:
        """Czy na stronie zmieści się jeszcze taki kawałek."""
        return self.y - height >= MARGIN + 20

    def _glyphs(self, text: str, bold: bool) -> list[list[int]]:
        table = _font("bold" if bold else "regular")[1]["glyphs"]
        return [table[char] for char in text if char in table]  # emoji i inne znaki spoza czcionki pomija

    def width(self, text: str, size: float, bold: bool = False) -> float:
        return sum(g[1] for g in self._glyphs(text, bold)) * size / 1000

    def fit(self, text: str, size: float, width: float, bold: bool = False) -> str:
        """Skraca tekst do szerokości kolumny."""
        if self.width(text, size, bold) <= width:
            return text
        while text and self.width(text + "…", size, bold) > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def text(self, x: float, y: float, text: str, size: float = 10, bold: bool = False, right: bool = False, grey: float = 0) -> None:
        if right:
            x -= self.width(text, size, bold)
        codes = "".join(f"{g[0]:04X}" for g in self._glyphs(text, bold))
        font = "F2" if bold else "F1"
        self.pages[-1].append(f"BT {grey:g} g /{font} {size:g} Tf {x:.1f} {y:.1f} Td <{codes}> Tj ET")

    def wrap(self, text: str, size: float, width: float, bold: bool = False) -> list[str]:
        """Dzieli tekst na wiersze; za długie słowo skraca."""
        lines = [""]
        for word in text.split():
            longer = f"{lines[-1]} {word}".strip()
            if self.width(longer, size, bold) <= width:
                lines[-1] = longer
            elif lines[-1]:
                lines.append(self.fit(word, size, width, bold))
            else:
                lines[-1] = self.fit(word, size, width, bold)
        return lines

    def paragraph(self, text: str, size: float = 10, bold: bool = False, grey: float = 0, gap: float = 4) -> None:
        """Akapit z zawijaniem wierszy."""
        for line in self.wrap(text, size, WIDTH - 2 * MARGIN, bold):
            if not self.room(size * 1.4):
                self.new_page()
            self.y -= size * 1.4
            self.text(MARGIN, self.y, line, size, bold, grey=grey)
        self.y -= gap

    def rule(self, y: float, grey: float = 0.8) -> None:
        self.pages[-1].append(f"{grey:g} G 0.6 w {MARGIN} {y:.1f} m {WIDTH - MARGIN} {y:.1f} l S")

    def table(self, columns: list[tuple[str, float, bool]], rows: list[list[str]], size: float = 9.5) -> None:
        """Tabela; kolumna to (nagłówek, szerokość, do prawej). Nagłówek powtarza się na każdej stronie."""
        height, step = size * 1.75, size * 1.25

        def split(cells: list[str], bold: bool) -> list[list[str]]:
            return [self.wrap(cell, size, c[1] - 8, bold) for c, cell in zip(columns, cells, strict=True)]

        def line(cells: list[list[str]], bold: bool) -> None:
            self.y -= height
            x = float(MARGIN)
            for (_, width, right), parts in zip(columns, cells, strict=True):
                for i, part in enumerate(parts):
                    self.text(x + width - 8 if right else x, self.y - i * step, part, size, bold, right)
                x += width
            self.y -= (max(map(len, cells)) - 1) * step
            self.rule(self.y - size * 0.45, 0.4 if bold else 0.85)

        def header() -> None:
            if any(c[0] for c in columns):
                line(split([c[0] for c in columns], True), True)

        if not self.room(height * 3):
            self.new_page()
        header()
        for row in rows:
            cells = split(row, False)
            if not self.room(height + (max(map(len, cells)) - 1) * step):
                self.new_page()
                header()
            line(cells, False)
        self.y -= 10

    def render(self) -> bytes:
        objects: list[bytes] = []

        def add(body: str | bytes) -> int:
            objects.append(body.encode("latin-1") if isinstance(body, str) else body)
            return len(objects)

        def stream(data: bytes, extra: str = "") -> int:
            packed = zlib.compress(data, 9)
            head = f"<< /Length {len(packed)} /Filter /FlateDecode {extra}>>\nstream\n".encode()
            return add(head + packed + b"\nendstream")

        catalog, tree = add(""), add("")
        fonts = []
        for name, label in (("regular", "AAAAAA+DejaVuSans"), ("bold", "AAAAAB+DejaVuSans-Bold")):
            data, info = _font(name)
            file = stream(data, f"/Length1 {len(data)} ")
            box = " ".join(map(str, info["bbox"]))
            descriptor = add(
                f"<< /Type /FontDescriptor /FontName /{label} /Flags 32 /FontBBox [{box}] /ItalicAngle 0 "
                f"/Ascent {info['ascent']} /Descent {info['descent']} /CapHeight 729 /StemV 80 /FontFile2 {file} 0 R >>"
            )
            glyphs = {g[0]: (char, g[1]) for char, g in info["glyphs"].items()}
            widths = " ".join(f"{gid} [{glyphs[gid][1]}]" for gid in sorted(glyphs))
            child = add(
                f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{label} /CIDToGIDMap /Identity /DW 600 /W [{widths}] "
                f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /FontDescriptor {descriptor} 0 R >>"
            )
            pairs = [f"<{gid:04X}> <{ord(glyphs[gid][0]):04X}>" for gid in sorted(glyphs)]
            blocks = [pairs[i : i + 100] for i in range(0, len(pairs), 100)]
            mapping = "\n".join(f"{len(b)} beginbfchar\n" + "\n".join(b) + "\nendbfchar" for b in blocks)
            unicode = stream(
                (
                    "/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /Polski def /CMapType 2 def\n"
                    f"1 begincodespacerange <0000> <FFFF> endcodespacerange\n{mapping}\nendcmap end end"
                ).encode()
            )
            fonts.append(
                add(
                    f"<< /Type /Font /Subtype /Type0 /BaseFont /{label} /Encoding /Identity-H "
                    f"/DescendantFonts [{child} 0 R] /ToUnicode {unicode} 0 R >>"
                )
            )
        kids = []
        for number, page in enumerate(self.pages, 1):
            self.pages.append(page)  # stopka trafia na właściwą stronę
            self.text(WIDTH - MARGIN, MARGIN - 14, f"{number} z {len(self.pages) - 1}", 8, right=True, grey=0.45)
            self.pages.pop()
            body = stream("\n".join(page).encode("latin-1"))
            kids.append(
                add(
                    f"<< /Type /Page /Parent {tree} 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] /Contents {body} 0 R "
                    f"/Resources << /Font << /F1 {fonts[0]} 0 R /F2 {fonts[1]} 0 R >> >> >>"
                )
            )
        title = ("\ufeff" + self.title).encode("utf-16-be").hex().upper()
        info_object = add(f"<< /Title <{title}> /Producer (Krwiodawca) >>")
        objects[catalog - 1] = f"<< /Type /Catalog /Pages {tree} 0 R /Lang (pl-PL) >>".encode()
        objects[tree - 1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(f'{k} 0 R' for k in kids)}] >>".encode()
        out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(objects, 1):
            offsets.append(len(out))
            out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
        start = len(out)
        out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
        out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
        out += f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R /Info {info_object} 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
        return bytes(out)
