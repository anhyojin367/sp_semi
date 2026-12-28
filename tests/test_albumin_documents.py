from types import SimpleNamespace as Row
from decimal import Decimal
import pytest
from sp_pdf_judger.albumin_checks import particle, denominator_check, selected_volume
from sp_pdf_judger.config import PASS_LABEL, HOLD_LABEL, FAIL_LABEL
from sp_pdf_judger.policy_engine import _numbered_stage_value
from sp_pdf_judger.rule_profile import albumin_profile


def test_scope():
    assert albumin_profile("동국알부민20%주")
    assert not albumin_profile("알부민 함유 백신")
    assert not albumin_profile("스카이코비원멀티주")


def test_plasma_table_order_and_units():
    nodes = [dict(name=f"원료혈장{i}", fields={"제조번호": lot})
             for i, lot in enumerate(("AAA", "BBB"), 1)]
    row = Row(record_type="content", section_path=[{"title": "원료혈장"}],
              content="제조번호 | Pooling 일자 | 제조량(L)\nBBB | 2026.02.02 | 11\nAAA | 2026.01.01 | 12.5")
    assert _numbered_stage_value(nodes[0], nodes, [row], "제조량")[1] == "12.5 L"
    assert _numbered_stage_value(nodes[1], nodes, [row], "제조년월일")[1] == "2026.02.02"
    row.content = row.content.replace("BBB", "AAA")
    assert _numbered_stage_value(nodes[0], nodes, [row], "제조량") is None


@pytest.mark.parametrize("value,expected", [("2", PASS_LABEL), ("2.01", FAIL_LABEL), ("-1", HOLD_LABEL)])
def test_volume_specific_limit(value, expected):
    row = Row(test_name="불용성미립자시험(25 ㎛)", result=value + " EA/mL",
              criteria="□ 50 mL, 25 ㎛ 이상: ≤ 600 EA/용기\n■ 100 mL, 25 ㎛ 이상: ≤ 3 EA/mL")
    pages = [("permit", 5, "2.4.1.20. 불용성미립자시험(25 ㎛)\n100 mL: 25 ㎛ 이상 2 EA/mL 이하")]
    assert particle(row, Decimal(100), pages, True)[0] == expected
    assert particle(row, None, pages, True)[0] == HOLD_LABEL
    assert particle(row, Decimal(100), pages * 2, True)[0] == HOLD_LABEL


def test_ambiguous_package_not_guessed():
    rows = [Row(record_type="content", content="포장단위 | □ 50 mL ■ 100 밀리리터")]
    assert selected_volume(rows) == 100
    rows.append(Row(record_type="content", content="용기형태 ■ 50 mL"))
    assert selected_volume(rows) is None


@pytest.mark.parametrize("value,status", [("5 cfu/100 mL", PASS_LABEL), ("11 cfu/100 mL", FAIL_LABEL),
                                          ("5 cfu/10 mL", HOLD_LABEL)])
def test_denominator_is_not_threshold(value, status):
    row = Row(criteria="10 cfu/100 mL 이하", result=value, test_name="바이오버든시험")
    assert denominator_check(row, [], False)[0] == status
    assert denominator_check(row, [], True)[0] == HOLD_LABEL


def test_checked_round_only():
    from sp_pdf_judger.albumin_checks import checked_total
    row = Row(test_name="발열성물질시험", criteria="□ TR ≤ 1 ℃ (1회)\n■ TR < 2 ℃ (2회)", result="TR: 2 ℃")
    assert checked_total(row, [], False)[0] == FAIL_LABEL
    row.result = "TR: 1.9 ℃"
    assert checked_total(row, [], False)[0] == PASS_LABEL
    assert checked_total(row, [], True)[0] == HOLD_LABEL
    row.criteria = row.criteria.replace("□", "■")
    assert checked_total(row, [], False)[0] == HOLD_LABEL


def test_sp_only_denominator_replaces_generic_unit_error():
    from sp_pdf_judger.albumin_checks import apply_checks
    row = Row(test_name="바이오버든시험", order_idx=3, criteria="10 cfu/100 mL 이하",
              result="5 cfu/100 mL", record_type="test", ocr_suspect=False,
              section_path=[{"title": "원획분"}])
    ev = Row(test_name=row.test_name, order_idx=3, lot_judgements=[],
             final_status=FAIL_LABEL, reason="단위 불일치")
    ctx = Row(product="동국알부민20%주", records=[row], permit_pages=[])
    apply_checks(ctx, [ev], False, [], None)
    assert ev.final_status == PASS_LABEL and "단위 불일치" not in ev.reason
    row.result = "11 cfu/100 mL"
    apply_checks(ctx, [ev], False, [], None)
    assert ev.final_status == FAIL_LABEL


def test_new_round_format_and_table_evidence():
    from sp_pdf_judger.albumin_checks import checked_total
    row = Row(test_name="발열성물질시험", criteria="■ 합 1.3 ℃ 이하 (1회) □ 합 5 ℃ 미만 (3회)",
              result="합 0.5 ℃", result_table={"rows": [
                  {"온도차(℃)": "0.20 ℃", "온도차의 합(℃)": "0.50 ℃"},
                  {"온도차(℃)": "0.30 ℃", "온도차의 합(℃)": None}]})
    pages = [("permit", 4, "2.4.1.12. 발열성물질시험\n1 회: 합 1.3 ℃ 이하\n3 회: 합 5 ℃ 미만")]
    assert checked_total(row, pages, True)[0] == PASS_LABEL
    row.result_table["rows"][1]["온도차(℃)"] = "0.4 ℃"
    assert checked_total(row, pages, True)[0] == HOLD_LABEL
    row.result_table = None
    row.criteria = "■ 합 5 ℃ 미만 (3회)"
    row.result = "합 5 ℃"
    assert checked_total(row, pages, True)[0] == FAIL_LABEL


def test_permit_numeric_stage_isolation():
    from sp_pdf_judger.albumin_checks import compare_numeric
    r = Row(section_path=[{"title": "최종원액"}], test_name="pH측정시험", criteria="6.7 ~ 7.3", result="6.95")
    pages = [("p", 3, "2.3. 최종원액\n2.3.1. 최종원액에 대한 시험\n2.3.1.1. pH 측정시험\n법에 따르며, pH는 6.7~7.3이어야 한다.")]
    assert compare_numeric(r, pages, True)[0] == PASS_LABEL
    assert compare_numeric(r, pages * 2, True)[0] == HOLD_LABEL
    r.section_path = [{"title": "완제의약품"}]
    assert compare_numeric(r, pages, True)[0] == HOLD_LABEL
    r.result = "7.31"
    assert compare_numeric(r, pages, True)[0] == FAIL_LABEL


@pytest.mark.parametrize("value,expected", [("145 mmol/L, 100%", PASS_LABEL), ("145 mmol/L", HOLD_LABEL),
                                            ("161 mmol/L, 100%", FAIL_LABEL), ("145 mmol/L, 106%", FAIL_LABEL)])
def test_compound_requires_both_conditions(value, expected):
    from sp_pdf_judger.albumin_checks import compare_compound
    r = Row(test_name="나트륨함량시험", criteria="160 mmol/L 이하이며, 표시량의 95% ~ 105%", result=value)
    assert compare_compound(r, [], False)[0] == expected


def test_color_alone_cannot_establish_transparency():
    from sp_pdf_judger.albumin_checks import compare_compound
    r = Row(test_name="성상시험", criteria="담황색을 띠는 투명한 액", result="담황색")
    assert compare_compound(r, [], False)[0] == HOLD_LABEL
