"""Reading the report files that carry no text: every page is a picture.

A few portfolio companies file their reports as pictures of pages (clean prints of their accounting
software, not scans of paper; one company files its text as drawn outlines). The pages are read
with RapidOCR (PP-OCR models through onnxruntime, both Apache-2.0), an optional dependency:
without it these reports stay unread and nothing else changes.

Reading a page takes about a minute on a CPU, so it is a batch step of its own
(``funds.ocr_scans``), never part of a download. What comes out is text in the shape the report
parser already reads: one line per row of a table. Rows are told apart by the table's rulings, so a
cell that wraps onto three lines stays in its row.

A figure read from a picture can be wrong where one read from text cannot. The parser therefore
accepts such a report only when its numbers agree with each other (see ``fund_reports``).
"""
from __future__ import annotations

import io
import re

MAX_PAGES = 6                    # the fund's own figures and its share table come first; the rest is not read
_STOP = re.compile(r"^(?:[A-Z]\.\s?GRUP\s?TOPLAM|GRUP TOPLAMI)", re.M)      # the line that closes the first group of the portfolio table
_engine = None


def available() -> bool:
    try:
        import numpy  # noqa: F401
        import rapidocr_onnxruntime  # noqa: F401
    except Exception:  # noqa: BLE001 - not installed, or a broken native library: the same to the caller
        return False
    return True


def _runs(mask) -> list[tuple[int, int]]:
    out, start = [], None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(mask)))
    return out


def bands(grey, scale: float = 1.0) -> list[tuple[int, int, bool]]:
    """The strips of a page picture's tables as ``(top, bottom, shaded)``.

    The background of each pixel row (its median: ink is always the minority) is white, or grey
    where a ruling or a shaded row runs. A grey run a few pixels thick is a ruling; a thicker one
    is a block of shaded rows (headers, totals). A white strip between two of either is one row of
    a table, however many lines its cells wrap onto; inside a shaded block the rows are told apart
    by their height on the page. ``scale`` is the picture's resolution over 192 dpi, the one the
    pixel sizes here are for."""
    import numpy as np

    grey_row = np.median(grey, axis=1) < 245
    marks = [(a, b, b - a > 8 * scale) for a, b in _runs(grey_row)]      # (top, bottom, a shaded block and not a ruling)
    out = [(int(a), int(b), True) for a, b, block in marks if block]
    for (_, above, _), (below, _, _) in zip(marks, marks[1:]):
        if 14 * scale <= below - above <= 260 * scale:
            out.append((int(above), int(below), False))
    return sorted(out)


def lines_of(boxes: list[tuple[float, float, float, float, str]], rows: list[tuple[int, int, bool]]) -> list[str]:
    """Text lines from OCR boxes ``(x0, y0, x1, y1, text)``. Boxes inside a table row (a white strip
    between two rulings) make one line, read left to right, a wrapped cell top to bottom. Anywhere
    else (titles, shaded header and total rows) boxes at the same height make a line."""
    placed: dict[int, list] = {}
    free = []
    for box in boxes:
        mid = (box[1] + box[3]) / 2
        row = next((i for i, (top, bottom, shaded) in enumerate(rows) if top <= mid < bottom and not shaded), None)
        (placed.setdefault(row, []) if row is not None else free).append(box)
    lines: list[tuple[float, str]] = []
    for row, items in placed.items():
        items.sort(key=lambda b: (round(b[0] / 10), b[1]))
        lines.append((rows[row][0], " ".join(b[4] for b in items)))
    free.sort(key=lambda b: (b[1] + b[3]) / 2)
    current: list = []
    anchor = height = 0.0                               # the height on the page of the line being gathered, and of its first box
    for box in free:
        mid = (box[1] + box[3]) / 2
        if current and mid - anchor > 0.6 * height:
            lines.append((anchor, " ".join(b[4] for b in sorted(current, key=lambda b: b[0]))))
            current = []
        if not current:
            anchor, height = mid, box[3] - box[1]
        current.append(box)
    if current:
        lines.append((anchor, " ".join(b[4] for b in sorted(current, key=lambda b: b[0]))))
    return [text for _, text in sorted(lines, key=lambda x: x[0])]


def engine():
    """One OCR engine per process. A few threads each: the batch runs several processes side by side."""
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR

        # pages are read at full size: scaled down to the library's default 2000 px, the ticker column is lost next to a wrapped name
        _engine = RapidOCR(intra_op_num_threads=4, max_side_len=4000)
    return _engine


def ocr_text(pdf: bytes, max_pages: int = MAX_PAGES) -> str:
    """The text of a report whose pages are pictures: its first pages, up to the one that closes
    the share table. Raises ImportError when the OCR library is not installed."""
    import numpy as np
    import pdfplumber

    read = engine()
    pages: list[str] = []
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        for page in doc.pages[:max_pages]:
            picture = max(page.images, key=lambda im: im["width"] * im["height"], default=None)
            # A page picture is read at one and a half times its own resolution: at its own, digits in narrow
            # columns come out cut or doubled ("3,066, 6,000.00"). A page of drawn outlines is rendered fine.
            dpi = min(300, max(200, round(108 * picture["srcsize"][0] / picture["width"]))) if picture and picture.get("srcsize") else 300
            image = page.to_image(resolution=dpi).original.convert("RGB")
            result, _ = read(np.array(image), use_cls=False)
            boxes = [(min(p[0] for p in box), min(p[1] for p in box), max(p[0] for p in box), max(p[1] for p in box), str(text))
                     for box, text, _ in result or []]
            text = "\n".join(lines_of(boxes, bands(np.array(image.convert("L")), dpi / 192)))
            pages.append(text)
            if _STOP.search(text.upper()):
                break
    return "\n".join(pages)
