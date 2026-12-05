from types import SimpleNamespace as NS

import pytest
from streamlit.testing.v1 import AppTest

import sp_app as app
from sp_pdf_judger import permit_catalog
from sp_pdf_judger.config import FAIL_LABEL, HOLD_LABEL, PASS_LABEL
from sp_pdf_judger.document_only import document_checks, restrict_unsubstantiated
from sp_pdf_judger.policy_engine import _numbered_stage_value, _batch_values_equal
from sp_pdf_judger.schemas import Evaluation, ExtractedRecord


def test_unlinked_upload_never_selects_catalog(monkeypatch, tmp_path):
    monkeypatch.setattr(permit_catalog, "resolve_permits", lambda *a: pytest.fail("implicit permit"))
    empty = permit_catalog.resolve_submission_permits([], "A", "B")
    assert not empty.paths and empty.policy is None
    linked = permit_catalog.resolve_submission_permits([tmp_path/"missing.pdf"], "A", "B")
    assert linked.errors and linked.policy.authoritative
    assert linked.fingerprint != empty.fingerprint


@pytest.mark.parametrize("criterion", [None, "허가서 참조", "허가서 기준 확인 필요", "허가사항에 따름"])
def test_missing_basis_holds_each_row_without_changing_direct_results(criterion):
    ev = Evaluation(criteria=criterion, final_status=PASS_LABEL, lot_judgements=[dict(status=PASS_LABEL)])
    direct = Evaluation(criteria="10개 이상", result="9개", final_status=FAIL_LABEL)
    restrict_unsubstantiated([ev, direct])
    assert ev.final_status == ev.lot_judgements[0]["status"] == HOLD_LABEL
    assert direct.final_status == FAIL_LABEL


def content(stage, text, page):
    return ExtractedRecord(record_type="content", section_path=[dict(title=stage), dict(title="정보")],
                           content=text, page_start=page, page_end=page)


def test_batch_lookup_uses_stage_and_id_not_row_position():
    nodes = [dict(name=f"단계{i}", fields={"제조번호": key}) for i,key in enumerate(["X","Y"],1)]
    table = content("단계", "제조번호 | 제조량\nY | 7 kg\nX | 2 kg", 4)
    other = content("다른 단계", table.content, 5)
    assert _numbered_stage_value(nodes[0],nodes,[other,table],"제조량") == (table,"2 kg")
    assert _batch_values_equal("제조량","2.00 kg","2kg")
    assert not _batch_values_equal("제조량","2 kg","3 kg")
    table.content += "\nX | 5 kg"
    assert _numbered_stage_value(nodes[0],nodes,[table],"제조량") is None


def test_cross_reference_and_uncertain_site_are_separate():
    summary = content("요약", "A | | 제조번호 | X1\nA | | 제조원 | 본사", 2)
    detail = content("A", "제조원 | 도로명 주소", 3)
    ref = content("B", "사용된 A | X2", 4)
    warning = content("C", "", 5)
    warning.source_types = ["table_parse_warning"]
    checks = document_checks([summary,detail,ref,warning], 20)
    assert [e.final_status for e in checks] == [HOLD_LABEL,HOLD_LABEL,FAIL_LABEL]
    assert "X1" in checks[-1].reason and "X2" in checks[-1].reason


def test_unknown_product_without_diagram_reaches_final_link(monkeypatch,tmp_path):
    pdf = tmp_path / "input.pdf"
    pdf.touch()
    summary = tmp_path / "summary.csv"
    summary.touch()
    doc = NS(path=pdf,company="A",product="unknown-fixture",permit_files=[])
    assert app._find_simulation_csv_dir(doc.product) is None
    monkeypatch.setattr(app,"_document_from_pdf",lambda _:doc)
    monkeypatch.setattr(app,"_load_judgement_bridge",lambda:{
        "forget_failed_judgement_attempt":lambda _:None,
        "get_judgement_job":lambda **kw:NS(future=NS(done=lambda:True,result=lambda:{"summary_after_path":summary})),
    })
    monkeypatch.setattr(app,"_cached_simulation_artifacts_for_doc",lambda *a,**k:None)
    monkeypatch.setattr(app,"_render_reference_filter_controls",lambda _: {})
    monkeypatch.setattr(app,"_filter_reference_documents",lambda _: [])
    source = f"""
import sp_app as app
from pathlib import Path
doc=app._document_from_pdf(Path({str(pdf)!r}))
app._render_reference_panel(doc, [], dict(ok=False, matched=None))
"""
    page = AppTest.from_string(source,default_timeout=10).run()
    button = next(b for b in page.button if b.label == "검수 진행")
    assert not button.disabled
    button.click().run()
    assert not page.exception and not page.error
    assert any("view=judge_final" in m.value for m in page.markdown)


@pytest.mark.parametrize("value, expected", [("145", HOLD_LABEL), ("152", FAIL_LABEL)])
def test_independent_upper_bound_with_missing_percentage(value, expected):
    ev = Evaluation(criteria="150 mmol/L 이하이며, 표시량의 90%~105%", result=value+" mmol/L")
    restrict_unsubstantiated([ev])
    assert ev.final_status == expected


def test_limit_reason_preserves_both_comparators():
    from sp_pdf_judger.judgement import _judge_limit_expression_text

    status, _, _, criterion, result = _judge_limit_expression_text(
        "2.0 EU/mL 이하", "0.1 EU/mL 미만"
    )
    assert status == PASS_LABEL
    assert criterion == "2.0 EU/mL 이하"
    assert result == "0.1 EU/mL 미만"
