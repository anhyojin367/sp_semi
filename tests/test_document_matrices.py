from types import SimpleNamespace as NS
from sp_pdf_judger.sp_table_result_generalizer import expand_table_record_to_test_records as expand
import json
from sp_flowchart_data import submission_graph_json
from sp_sim2_viewer import build_simulation_html
from sp_pdf_judger.source_layout import display_cell


def test_transposed_criteria_follow_columns():
    rows = [["시험방법", "A", "B"], ["시험기준", "10 이하", "20 이상"], ["시험결과", "8", "15"]]
    items = expand({"tables": [{"columns": ["", "가", "나"], "rows": rows}]})
    assert [(r["test_name"], r["criteria"], r["result"]) for r in items] == [
        ("가", "10 이하", "8"), ("나", "20 이상", "15")]


def test_na_stays_attached_and_blank_basis_never_borrows_neighbour():
    rows = [["가", "해 당 없 음", "", "해 당 없 음"], ["나", "B", "정상", "정상"]]
    items = expand({"tables": [{"columns": ["시험명", "방법", "시험기준", "시험결과"], "rows": rows}]})
    assert [(r["criteria"], r["result"]) for r in items] == [("기준 미기재", "해당 없음"), ("정상", "정상")]
    assert display_cell("혈장시험기 관") == "혈장시험기관"
    assert display_cell("AB 123") == "AB 123"


def test_pdf_animation_uses_only_document_edges_and_preserves_summary(tmp_path):
    summary = tmp_path / "summary.csv"
    summary.write_text("name,pass,fail,hold,total\nA,1,0,0,1\n공통,0,1,0,1\n전체,1,1,0,2\n", encoding="utf-8-sig")
    diagram = dict(nodes=[dict(node_id="1", name="A"), dict(node_id="2", name="B")],
                   edges=[{"from": "1", "to": "2"}])
    result = NS(extracted_records=[NS(diagram_data=diagram)])
    graph = submission_graph_json("sample", result, summary)
    data = json.loads(graph)
    assert len(data["edges"]) == 1
    assert data["layers"][-1] == data["summary_only"]
    assert sum(n["total_count"] for n in data["nodes"]) == 2
    page = build_simulation_html(graph, permit_enabled=False)
    assert "playDocument()" in page and "gsap.min.js" not in page
