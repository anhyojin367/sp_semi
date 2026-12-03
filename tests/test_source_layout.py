import importlib

from reportlab.pdfgen.canvas import Canvas
from sp_pdf_judger.source_layout import table_html


def test_information_tables_preserve_text_and_only_reuse_matching_cells():
    from sp_pdf_judger.source_layout import information_html

    original = [["항목", "값"], ["A", "1"], [None, "2"]]
    layout = '<table><tr><td rowspan="2">A</td></tr></table>'
    text = "앞 <설명>\n항목 | 값\nA | 1\n | 2\n뒤 설명\n항목 | 값\nA | 9\n | 2"
    html = information_html(text, [(original, layout)])
    assert html.count("<table") == 2
    assert html.count('rowspan="2"') == 1
    assert html.index("앞 &lt;설명&gt;") < html.index(layout) < html.index("뒤 설명") < html.index("<td>9</td>")
    assert information_html("단일 | 문장") == "단일 | 문장"
    assert information_html("a | b\nc | d | e") == "a | b\nc | d | e"


def test_pdf_merged_cells_render_in_information_body(tmp_path):
    from sp_pdf_judger.source_layout import information_html, page_tables

    pdf = tmp_path / "information.pdf"
    canvas = Canvas(str(pdf))
    for x in (50, 125, 200):
        canvas.line(x, 600, x, 680)
    for y in (600, 680):
        canvas.line(50, y, 200, y)
    canvas.line(125, 640, 200, 640)
    canvas.drawString(55, 655, "A")
    canvas.drawString(140, 655, "1")
    canvas.drawString(140, 615, "2")
    canvas.save()
    html = information_html("A | 1\n | 2", page_tables(pdf, {1})[1])
    assert 'rowspan="2"' in html
    assert ">1</td>" in html and ">2</td>" in html


def test_flattened_highlights_and_merged_source_cells(tmp_path, monkeypatch):
    monkeypatch.setenv("SP_TABLE_BACKEND", "pdfplumber")
    pdf = tmp_path / "layout.pdf"
    canvas = Canvas(str(pdf))
    canvas.setFillColorRGB(1, 1, 0)
    canvas.rect(45, 751, 100, 18, stroke=0, fill=1)
    canvas.setFillColorRGB(0, 0, 0)
    canvas.drawString(50, 755, "Marked value")
    canvas.drawString(160, 755, "outside")
    for x in (50, 200):
        canvas.line(x, 600, x, 680)
    for y in (600, 640, 680):
        canvas.line(50, y, 200, y)
    canvas.line(125, 600, 125, 640)
    canvas.drawString(55, 655, "<Merged>")
    canvas.drawString(55, 615, "left")
    canvas.save()
    page = importlib.import_module("json추출").PDFReader(pdf).read()[0]
    assert [mark["text"] for mark in page.highlights] == ["Marked value"]
    layout, = page.source_tables
    cells = layout["cells"]
    assert [(c["text"], c["colspan"]) for c in cells] == [("<Merged>", 2), ("left", 1), ("", 1)]
    assert 'colspan="2">&lt;Merged&gt;' in table_html(layout)

def test_hybrid_keeps_separate_table_and_uses_top_left_coordinates(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    module = importlib.import_module("json추출")
    def base_table(top):
        matrix = [["a", "b"]]
        return module.OrderedElement("table", "a | b", top, {"bbox": (10, top, 100, top+20), "table": matrix})
    elements = [base_table(20), base_table(100)]
    page = module.RawPage(1, "", [e.meta["table"] for e in elements], elements)
    monkeypatch.setenv("SP_TABLE_BACKEND", "hybrid")
    monkeypatch.setattr(module.BasePDFReader, "read", lambda reader: [page])
    import fitz
    import camelot
    doc = MagicMock()
    doc.__enter__.return_value = [SimpleNamespace(rect=SimpleNamespace(height=200))]
    monkeypatch.setattr(fitz, "open", lambda _: doc)
    table = SimpleNamespace(page=1, df=MagicMock(), cols=[(10, 55), (55, 100)], _bbox=(10, 160, 100, 180))
    table.df.values.tolist.return_value = [["first", "second"]]
    monkeypatch.setattr(camelot, "read_pdf", lambda *args, **kwargs: [table])
    [result] = module.PDFReader("example.pdf").read()
    assert result.tables == [[["first", "second"]], [["a", "b"]]]
    assert result.ordered_elements[0].meta["col_centers"] == [32.5, 77.5]
    assert result.ordered_elements[0].meta["bbox"] == (10, 20, 100, 40)
