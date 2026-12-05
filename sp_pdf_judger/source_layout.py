"""Preserve ruled cells and flattened yellow marks in PDF page coordinates."""
from html import escape
from pathlib import Path
import re

import fitz

from pdfplumber.utils import extract_text


def yellow_marks(page):
    marks = []
    for rect in page.rects:
        color = rect.get("non_stroking_color")
        if not (rect.get("fill") and isinstance(color, (tuple, list)) and len(color) == 3
                and min(color[:2]) >= 0.9 and color[2] <= 0.2):
            continue
        left, top, right, bottom = box = tuple(rect[k] for k in ("x0", "top", "x1", "bottom"))
        chars = [c for c in page.chars if left <= (c["x0"] + c["x1"]) / 2 < right
                 and top <= (c["top"] + c["bottom"]) / 2 < bottom]
        marks.append({"bbox": box, "text": extract_text(chars) if chars else ""})
    return marks


def table_layout(table, matrix):
    """Use cell boundaries on both axes, including the extent of merged cells."""
    xs = sorted({x for cell in table.cells for x in (cell[0], cell[2])})
    ys = sorted({y for cell in table.cells for y in (cell[1], cell[3])})
    cells = []
    for row, values in zip(table.rows, matrix):
        for box, value in zip(row.cells, values):
            if box is None:
                continue
            left, top, right, bottom = box
            r, c = ys.index(top), xs.index(left)
            cells.append({"row": r, "col": c, "rowspan": ys.index(bottom) - r,
                          "colspan": xs.index(right) - c, "text": value or "", "bbox": box})
    return {"bbox": table.bbox, "xs": xs, "ys": ys, "cells": cells}


def display_cell(value):
    # Limit repairs to unambiguous whole labels. Preserve codes, units and names.
    key = "".join(value.split())
    return {"해당없음": "해당 없음", "혈장시험기관": "혈장시험기관",
            "신청자": "신청자", "제품명": "제품명", "제조원": "제조원"}.get(key, value)


def table_html(layout):
    cells = {(cell["row"], cell["col"]): cell for cell in layout["cells"]}
    covered = set()
    rows = []
    for r in range(len(layout["ys"]) - 1):
        row = []
        for c in range(len(layout["xs"]) - 1):
            if (r, c) in covered:
                continue
            cell = cells.get((r, c), {})
            h, w = cell.get("rowspan", 1), cell.get("colspan", 1)
            covered.update((i, j) for i in range(r, r+h) for j in range(c, c+w))
            value = escape(display_cell(cell.get("text", ""))).replace("\n", "<br>")
            row.append(f'<td rowspan="{h}" colspan="{w}">{value}</td>')
        rows.append("<tr>" + "".join(row) + "</tr>")
    return '<table border="1" style="border-collapse:collapse">' + "".join(rows) + "</table>"


TABLE_STYLE = """
<style>
.sp-source-grid {max-width:100%;overflow-x:auto;margin:12px 0 18px;white-space:normal}
.sp-source-grid table {width:100%;min-width:24rem;color:#172554;background:white;line-height:1.55}
.sp-source-grid td {border:1px solid #b9c7da;padding:10px 14px;vertical-align:middle;
  white-space:pre-line;overflow-wrap:break-word;word-break:keep-all}
.sp-source-grid tr:first-child td {background:#edf3fa;font-weight:700}
.sp-source-grid td[rowspan]:first-child {background:#f4f7fb}
@media(max-width:640px) {
  .sp-test-field {grid-template-columns:minmax(0,1fr) auto!important;gap:6px!important}
  .sp-test-field > :first-child {grid-column:1/-1}
  .sp-review-tree details, .sp-review-tree .sp-leaf {margin-left:0!important;padding-inline:4px!important}
}
</style>
"""


def _grid(markup):
    return '<div class="sp-source-grid" tabindex="0">' + markup + '</div>'


def page_tables(pdf_path, numbers):
    """Read only relevant pages. Strict lines exclude shaded text backgrounds."""
    result = {}
    if not pdf_path or not Path(pdf_path).is_file() or not numbers:
        return result
    try:
        with fitz.open(pdf_path) as pdf:
            for number in sorted(numbers):
                if not 1 <= number <= len(pdf):
                    continue
                page = pdf[number - 1]
                for table in page.find_tables(strategy="lines_strict").tables:
                    if table.row_count < 2 or table.col_count < 2:
                        continue
                    matrix = table.extract()
                    layout = table_layout(table, matrix)
                    result.setdefault(number, []).append((matrix, _grid(table_html(layout))))
    except (OSError, RuntimeError, ValueError, IndexError, AttributeError, TypeError):
        # Older reviews may lack the PDF or have unsupported page geometry.
        return result
    return result


def _cell_key(matrix):
    return tuple(tuple("".join((cell or "").split()) for cell in row) for row in matrix)


def information_html(text, tables=()):
    """Replace rectangular pipe blocks in place. Only restore spans on an exact cell match."""
    parts = []
    for block in re.split(r"((?:^[^\n]*\|[^\n]*(?:\n|$))+)", text, flags=re.M):
        lines = block.splitlines()
        if len(lines) < 2 or not all("|" in line for line in lines):
            parts.append(escape(block))
            continue
        matrix = [[cell.strip() for cell in line.split("|")] for line in lines]
        if len({len(row) for row in matrix}) != 1:
            parts.append(escape(block))
            continue
        key = _cell_key(matrix)
        matches = [markup for cells, markup in tables if _cell_key(cells) == key]
        if len(matches) == 1:
            parts.append(matches[0])
        else:
            rows = "".join("<tr>" + "".join("<td>" + escape(display_cell(cell)) + "</td>" for cell in row)
                           + "</tr>" for row in matrix)
            parts.append(_grid('<table style="border-collapse:collapse">' + rows + '</table>'))
    return "".join(parts)
