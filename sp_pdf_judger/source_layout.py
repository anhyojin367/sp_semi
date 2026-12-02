"""Preserve ruled cells and flattened yellow marks in PDF page coordinates."""
from html import escape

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
            value = escape(cell.get("text", "")).replace("\n", "<br>")
            row.append(f'<td rowspan="{h}" colspan="{w}">{value}</td>')
        rows.append("<tr>" + "".join(row) + "</tr>")
    return '<table border="1" style="border-collapse:collapse">' + "".join(rows) + "</table>"
