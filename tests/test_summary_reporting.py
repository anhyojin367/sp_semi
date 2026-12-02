from dataclasses import replace
from pathlib import Path

import pytest

from sp_pdf_judger.config import FAIL_LABEL, HOLD_LABEL, PASS_LABEL
from sp_pdf_judger.extractor import extract_records
from sp_pdf_judger.judgement import JudgeEngine
from sp_pdf_judger.llm import JudgeResponse
from sp_pdf_judger.permit_catalog import resolve_submission_permits
from sp_pdf_judger.permit_llm_protocol import parse_candidates
from sp_pdf_judger.permit_pdf_store import PermitPdfStore
from sp_pdf_judger.summary_reporting import compare_summary_observations, matches_liquid_appearance_option


@pytest.mark.parametrize("value,expected", [
    ("약간 탁한 액상", True), ("무색 투명한 액체", True),
    ("탁한 액상", False), ("투명한 액상", False), ("약간 탁한 액상, 이물 있음", False),
])
def test_complete_appearance_option(value, expected):
    assert matches_liquid_appearance_option("무색 투명 또는 약간 탁한 액상", value) is expected


@pytest.mark.parametrize("case", ["D00", "D06"])
def test_summary_comparison_from_original_pdfs(case, tmp_path):
    folder = Path(__file__).resolve().parents[1] / "더미데이터"
    sp = next(folder.glob(f"{case}_*.pdf"), None)
    permit = next(folder.glob("*더미허가문서*.pdf"), None)
    if sp is None or permit is None:
        pytest.skip("private source PDFs are unavailable")
    records = extract_records(sp, tmp_path)
    policy = resolve_submission_permits([permit], None, None).policy
    store = PermitPdfStore([permit], policy)

    class HoldClient:
        enabled = True

        def explain(self, **kwargs):
            # Exercise the authoritative branch even with a missing-detail HOLD.
            if not kwargs.get("authoritative_permit"):
                return None
            candidates = parse_candidates(kwargs["rag_contexts"][0])
            candidate = next(c for c in candidates if c.title == title and stage in "".join(c.stage.split()))
            return JudgeResponse(status=HOLD_LABEL, reason="상세 기재 확인",
                                 matched_permit_test=candidate.stage, permit_match_status="matched",
                                 permit_basis=candidate.text, permit_acceptance_basis=list(candidate.clauses))

    engine = JudgeEngine(None, HoldClient(), store, policy)
    observed = []
    for record in records:
        if record.section_number == "4.2" and record.test_name == "성상":
            stage, title = "최종원액", "성상"
            verdict = engine.judge_record(record)
            assert verdict.final_status == PASS_LABEL
            assert verdict.source == "sp_summary_observations"
            continue
        if record.test_name == "③ 유정란접종시험" and "CHO 마스터 세포주" in record.section_title:
            title, stage = "유정란접종시험", "CHO마스터세포주"
        elif record.test_name == "성상" and "중간체원액" in record.section_title:
            title, stage = "성상", "".join(record.section_title.split()).removesuffix("에대한시험")
        else:
            continue
        verdict = engine.judge_record(record)
        assert verdict.final_status == PASS_LABEL
        assert verdict.source == "sp_summary_observations"
        observed.append(record.result)
        entry = engine.comparison_bases[record.order_idx][-1]
        assert entry["permit_review_status"] == HOLD_LABEL
        candidate = next(c for c in parse_candidates(engine._get_permit_context(record))
                         if c.title == title and stage in "".join(c.stage.split()))
        def compare(result, basis=candidate.text):
            return compare_summary_observations(replace(record, result=result), candidate.stage, basis)
        assert compare(record.result, candidate.text + " 별도 조건.") is None
        if title == "유정란접종시험":
            for result in ["79%, 혈구응집반응 없음, 95%", "95%, 혈구응집반응 없음, 79%", "95%, 혈구응집반응 있음, 95%"]:
                assert compare(result)[0] == FAIL_LABEL
            assert compare("80%, 혈구응집반응 없음, 80%")[0] == PASS_LABEL
            assert compare("95%, 없음, 95%")[0] == PASS_LABEL
            assert compare("95%, 있음, 95%")[0] == FAIL_LABEL
            assert compare("95%, 혈구응집반응 없음")[0] == HOLD_LABEL
        else:
            assert compare("황색의 액체")[0] == PASS_LABEL
            assert compare("투명한 액체")[0] == PASS_LABEL
            assert compare("투명한 적색 액체") is None
    assert sorted(observed) == sorted(["95%, 혈구응집반응 없음, 95%", "투명한 액상", "황색의 액상"])
