from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import fitz

import sp_pdf_judger.pipeline as pipeline_module
from sp_pdf_judger.config import FAIL_LABEL, HOLD_LABEL, PASS_LABEL
from sp_pdf_judger.hierarchy import build_document_tree
from sp_pdf_judger.permit_catalog import PermitPolicy, ResolvedPermit
from sp_pdf_judger.permit_llm_protocol import (
    GroundedConditionDecision,
    GroundedGroupResponse,
)
from sp_pdf_judger.permit_models import PermitChunk, PermitCondition
from sp_pdf_judger.schemas import Evaluation, ExtractedRecord


TARGET_POLICY = PermitPolicy(
    "sky-grouped",
    True,
    True,
    True,
    "native",
    "deterministic_first",
)
LEGACY_POLICY = PermitPolicy("linked-legacy", True, True, True, "native")


def _chunk(evidence_id: str = "permit-evidence") -> PermitChunk:
    return PermitChunk(
        source_file="permit.pdf",
        page_number=4,
        section_number="2.1.1",
        title="생존율시험",
        text="생존율은 80% 이상이어야 한다.",
        page_start=4,
        page_end=4,
        section_path_titles=("Component A 중간체원액", "생존율시험"),
        normalized_test_name="생존율시험",
        normalized_stage_path="Component A 중간체원액",
        evidence_id=evidence_id,
    )


def _numeric_condition(evidence_id: str = "permit-evidence") -> PermitCondition:
    return PermitCondition(
        condition_id="survival-at-least-80",
        evidence_id=evidence_id,
        clause_index=0,
        kind="compare",
        operator=">=",
        value=Decimal("80"),
        unit="%",
        lower=None,
        upper=None,
        lower_inclusive=True,
        upper_inclusive=True,
        children=(),
        quote="생존율은 80% 이상이어야 한다.",
        stage_key="Component A 중간체원액",
        test_key="생존율시험",
        metric_key="survival_rate",
    )


def _semantic_condition(evidence_id: str = "permit-evidence") -> PermitCondition:
    return PermitCondition(
        condition_id="sequence-must-match",
        evidence_id=evidence_id,
        clause_index=0,
        kind="unparsed",
        operator=None,
        value=None,
        unit=None,
        lower=None,
        upper=None,
        lower_inclusive=True,
        upper_inclusive=True,
        children=(),
        quote="예상되는 염기서열과 일치하여야 한다.",
        stage_key="Component A 중간체원액",
        test_key="생존율시험",
        metric_key="unparsed",
    )


class _Store:
    def __init__(self, tmp_path: Path, policy: PermitPolicy, condition: PermitCondition):
        self.policy = policy
        self.permit_pdf_paths = [tmp_path / "private" / "permit.pdf"]
        self.chunks = [_chunk(condition.evidence_id)]
        self.conditions = [condition]
        self.source_documents = []
        self.extraction_errors = []
        self.index_diagnostics = []
        self.aliases = None

    @property
    def enabled(self):
        return bool(self.chunks)

    def configure_search_aliases(self, aliases):
        self.aliases = aliases

    def search(self, _record, top_k=12):
        return self.chunks[:top_k]

    def chunk_count_for_path(self, _path):
        return len(self.chunks)


class _Rag:
    docs = []
    loaded_sources = []

    def search(self, *_args, **_kwargs):
        return []


class _GroupClient:
    def __init__(self, *, semantic_status: str = PASS_LABEL, **_kwargs):
        self.enabled = True
        self.model = "offline-test"
        self.call_count = 0
        self.success_count = 0
        self.last_error = ""
        self.permit_audit = []
        self.semantic_status = semantic_status

    def set_domain_detail_context(self, _context):
        return None

    def explain_permit_group_once(self, *, group, candidates, conditions, executions):
        self.call_count += 1
        self.success_count += 1
        self.permit_audit.append({"group_id": group.group_id, "event": "group_response_parsed"})
        result_fact_ids = [fact.fact_id for fact in group.facts if fact.field == "result"]
        status = {
            PASS_LABEL: "pass",
            FAIL_LABEL: "fail",
            HOLD_LABEL: "hold",
        }[self.semantic_status]
        return GroundedGroupResponse(
            selected_evidence_id=candidates[0].evidence_id,
            decisions=[
                GroundedConditionDecision(
                    condition_id=condition.condition_id,
                    status=status,
                    fact_ids=result_fact_ids if status != "hold" else [],
                    quote=condition.quote,
                )
                for condition in conditions
            ],
            status=self.semantic_status,
            reason="provider text must not be persisted",
        )


def _record(order: int, result: str, *, batch: str | None = "LOT-A") -> ExtractedRecord:
    return ExtractedRecord(
        record_type="test",
        order_idx=order,
        section_number="5.2.1",
        section_title="Component A 중간체원액",
        test_name="생존율시험",
        criteria="제출 화면 원래 기준",
        result=result,
        method="명시 시험법",
        test_date="2026.08.01",
        test_period="2026.08.01 ~ 2026.08.04",
        remarks="원래 비고",
        page_start=order,
        page_end=order + 1,
        raw_text=f"원래 원문 {order}",
        batch_id=batch,
        batch_evidence=(
            {
                "source_kind": "explicit_table_column",
                "label": "제조번호",
                "quote": f"제조번호 {batch}",
            }
            if batch is not None
            else None
        ),
    )


def _stage_info(order: int, batch: str = "LOT-A") -> ExtractedRecord:
    text = f"제조번호 {batch}"
    return ExtractedRecord(
        record_type="content",
        order_idx=order,
        section_title="Component A 중간체원액 정보",
        section_path=[{"title": "Component A 중간체원액 정보"}],
        content=text,
        raw_text=text,
        normalized_text=text,
        page_start=order,
        page_end=order,
    )


def _static(pdf_path: Path):
    return SimpleNamespace(
        pdf_path=pdf_path,
        metadata={},
        preview_image_path=pdf_path.with_suffix(".png"),
        manufacturing_summary_page_numbers=[],
        manufacturing_summary_image_paths=[],
    )


def _write_pdf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as document:
        document.new_page()
        document.save(path)


@pytest.fixture
def quiet_pipeline(monkeypatch):
    monkeypatch.setattr(pipeline_module, "UcumRagStore", _Rag)
    monkeypatch.setattr(pipeline_module, "evaluate_policies", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        pipeline_module,
        "summarize_manufacturing_policies",
        lambda *_args, **_kwargs: (None, None, {}),
    )
    monkeypatch.setattr(
        pipeline_module,
        "manufacturing_policy_cards",
        lambda *_args, **_kwargs: [],
    )

    def make(tmp_path, policy, condition, *, client_type=_GroupClient):
        store = _Store(tmp_path, policy, condition)
        client = client_type()
        monkeypatch.setattr(pipeline_module, "PermitPdfStore", lambda *_args, **_kwargs: store)
        monkeypatch.setattr(pipeline_module, "ClovaJudgeClient", lambda **_kwargs: client)
        resolution = ResolvedPermit(
            policy=policy,
            paths=(),
            fingerprint="permit-fingerprint",
            errors=(),
            catalog_valid=True,
            content_hashes=(),
        )
        pipeline = pipeline_module.DocumentJudgePipeline(
            company="SK bioscience",
            product="스카이코비원멀티주",
            permit_resolution=resolution,
        )
        return pipeline, store, client

    return make


def _test_evaluations(result):
    return [evaluation for evaluation in result.evaluations if evaluation.record_type == "test"]


def test_deterministic_group_fans_failure_to_every_member_without_llm(
    quiet_pipeline,
    tmp_path,
):
    pdf = tmp_path / "submission.pdf"
    _write_pdf(pdf)
    pipeline, _store, client = quiet_pipeline(
        tmp_path,
        TARGET_POLICY,
        _numeric_condition(),
    )
    records = [_record(10, "생존율 85%"), _record(20, "생존율 79%")]

    result = pipeline.run(
        pdf,
        extracted_records=records,
        static_result=_static(pdf),
    )

    evaluations = _test_evaluations(result)
    assert [evaluation.final_status for evaluation in evaluations] == [FAIL_LABEL, FAIL_LABEL]
    assert len(evaluations) == len(records)
    assert client.call_count == 0
    for record, evaluation in zip(records, evaluations):
        assert evaluation.criteria == record.criteria
        assert evaluation.result == record.result
        assert evaluation.method == record.method
        assert evaluation.test_date == record.test_date
        assert evaluation.test_period == record.test_period
        assert (evaluation.page_start, evaluation.page_end) == (record.page_start, record.page_end)
        assert evaluation.permit_group_id
        assert evaluation.permit_group_path == "deterministic"
        assert evaluation.permit_batch == "LOT-A"
        assert evaluation.permit_group_evidence["fact_ids"]

    assert result.metadata["permit_evaluation_mode"] == "deterministic_first"
    assert result.metadata["permit_group_raw_test_count"] == 2
    assert result.metadata["permit_group_count"] == 1
    assert result.metadata["permit_group_path_counts"] == {
        "deterministic": 1,
        "ambiguous_llm": 0,
        "hold_without_llm": 0,
    }
    assert result.metadata["permit_group_provider_calls"] == 0
    assert result.metadata["permit_group_estimated_saved_calls"] == 2


def test_grouping_uses_non_test_stage_inventory_before_fan_out(
    quiet_pipeline,
    tmp_path,
):
    pdf = tmp_path / "stage-inventory.pdf"
    _write_pdf(pdf)
    pipeline, _store, client = quiet_pipeline(
        tmp_path,
        TARGET_POLICY,
        _numeric_condition(),
    )
    records = [
        _stage_info(1),
        _record(10, "생존율 85%", batch=None),
        _record(20, "생존율 79%", batch=None),
    ]

    result = pipeline.run(
        pdf,
        extracted_records=records,
        static_result=_static(pdf),
    )

    evaluations = _test_evaluations(result)
    assert len(evaluations) == 2
    assert {evaluation.permit_batch for evaluation in evaluations} == {"LOT-A"}
    assert {evaluation.permit_group_id for evaluation in evaluations} != {None}
    assert len({evaluation.permit_group_id for evaluation in evaluations}) == 1
    assert result.metadata["permit_group_count"] == 1
    assert result.metadata["permit_group_raw_test_count"] == 2
    assert client.call_count == 0


def test_one_semantic_multi_member_group_spends_exactly_one_call(
    quiet_pipeline,
    tmp_path,
):
    pdf = tmp_path / "semantic.pdf"
    _write_pdf(pdf)
    pipeline, _store, client = quiet_pipeline(
        tmp_path,
        TARGET_POLICY,
        _semantic_condition(),
    )
    records = [
        _record(1, "예상 염기서열과 일치함"),
        _record(2, "예상 염기서열과 일치함"),
    ]

    result = pipeline.run(pdf, extracted_records=records, static_result=_static(pdf))

    assert [item.final_status for item in _test_evaluations(result)] == [PASS_LABEL, PASS_LABEL]
    assert client.call_count == client.success_count == 1
    assert result.metadata["permit_group_provider_calls"] == 1
    assert result.metadata["permit_group_estimated_saved_calls"] == 1
    assert result.metadata["permit_group_path_counts"]["ambiguous_llm"] == 1


def test_missing_member_result_keeps_the_whole_group_on_hold(
    quiet_pipeline,
    tmp_path,
):
    pdf = tmp_path / "missing.pdf"
    _write_pdf(pdf)
    pipeline, _store, client = quiet_pipeline(tmp_path, TARGET_POLICY, _numeric_condition())
    records = [_record(1, "생존율 85%"), _record(2, "")]

    result = pipeline.run(pdf, extracted_records=records, static_result=_static(pdf))

    assert [item.final_status for item in _test_evaluations(result)] == [HOLD_LABEL, HOLD_LABEL]
    assert client.call_count == 0
    assert result.metadata["permit_group_path_counts"]["hold_without_llm"] == 1


def test_genuine_permit_not_found_preserves_primary_record_verdict(
    quiet_pipeline,
    tmp_path,
):
    pdf = tmp_path / "not-found.pdf"
    _write_pdf(pdf)
    pipeline, store, client = quiet_pipeline(
        tmp_path,
        TARGET_POLICY,
        _numeric_condition(),
    )
    store.search = lambda *_args, **_kwargs: []
    record = _record(1, "적합")

    result = pipeline.run(
        pdf,
        extracted_records=[record],
        static_result=_static(pdf),
    )

    evaluation = _test_evaluations(result)[0]
    assert evaluation.final_status == PASS_LABEL
    assert evaluation.source == "rule_before"
    assert evaluation.result == "적합"
    assert evaluation.permit_group_id
    assert evaluation.permit_group_path == "primary_fallback"
    assert result.metadata["permit_group_path_counts"]["primary_fallback"] == 1
    assert client.call_count == 0


@pytest.mark.parametrize(
    "failure_mode",
    ("store_unavailable", "catalog_invalid", "index_unusable"),
)
def test_permit_infrastructure_failure_does_not_use_primary_pass_fallback(
    quiet_pipeline,
    tmp_path,
    failure_mode,
):
    pdf = tmp_path / f"{failure_mode}.pdf"
    _write_pdf(pdf)
    pipeline, store, client = quiet_pipeline(
        tmp_path,
        TARGET_POLICY,
        _numeric_condition(),
    )
    store.search = lambda *_args, **_kwargs: []
    if failure_mode == "store_unavailable":
        store.chunks = []
    elif failure_mode == "catalog_invalid":
        pipeline.judge_engine.permit_catalog_valid = False
    else:
        store.extraction_errors = ["permit index unusable"]

    result = pipeline.run(
        pdf,
        extracted_records=[_record(1, "적합")],
        static_result=_static(pdf),
    )

    evaluation = _test_evaluations(result)[0]
    assert evaluation.final_status == HOLD_LABEL
    assert evaluation.source == "permit_group_hold"
    assert evaluation.permit_group_path == "hold_without_llm"
    assert "primary_fallback" not in result.metadata["permit_group_path_counts"]
    assert client.call_count == 0


def test_group_fan_out_preserves_primary_table_lot_rows(
    quiet_pipeline,
    tmp_path,
):
    pdf = tmp_path / "table-rows.pdf"
    _write_pdf(pdf)
    pipeline, _store, _client = quiet_pipeline(
        tmp_path,
        TARGET_POLICY,
        _numeric_condition(),
    )
    lot_rows = [
        {
            "item_label": "바이러스",
            "item_value": "BpyV",
            "result": "적합",
            "status": PASS_LABEL,
            "display_columns": ["바이러스", "시험결과"],
            "display_values": {"바이러스": "BpyV", "시험결과": "적합"},
        }
    ]

    def primary(record):
        return Evaluation(
            order_idx=record.order_idx,
            record_type="test",
            test_name=record.test_name or "",
            criteria=record.criteria,
            result=record.result,
            final_status=PASS_LABEL,
            reason="기존 표 행 판정",
            source="rule_before",
            comparison_completed=True,
            lot_judgements=lot_rows,
        )

    pipeline.judge_engine.judge_record_primary = primary

    result = pipeline.run(
        pdf,
        extracted_records=[_record(1, "생존율 79%")],
        static_result=_static(pdf),
    )

    evaluation = _test_evaluations(result)[0]
    assert evaluation.final_status == FAIL_LABEL
    assert len(evaluation.lot_judgements) == 1
    judged_row = evaluation.lot_judgements[0]
    for key in (
        "item_label",
        "item_value",
        "result",
        "display_columns",
        "display_values",
    ):
        assert judged_row[key] == lot_rows[0][key]
    assert judged_row["status"] == FAIL_LABEL
    assert judged_row["source"] == evaluation.source
    assert judged_row["reason"] == evaluation.reason
    assert result.summary.passed == 0
    assert result.summary.failed == 1
    assert result.summary.held == 0


def test_legacy_policy_never_enters_group_branch(
    quiet_pipeline,
    monkeypatch,
    tmp_path,
):
    pdf = tmp_path / "legacy.pdf"
    _write_pdf(pdf)
    pipeline, _store, client = quiet_pipeline(tmp_path, LEGACY_POLICY, _numeric_condition())
    calls = []

    def legacy(record):
        calls.append(record.order_idx)
        return Evaluation(
            order_idx=record.order_idx,
            record_type="test",
            test_name=record.test_name or "",
            criteria=record.criteria,
            result=record.result,
            final_status=PASS_LABEL,
            reason=f"legacy-{record.order_idx}",
            source="legacy-source",
        )

    pipeline.judge_engine.judge_record = legacy
    monkeypatch.setattr(
        pipeline_module,
        "build_permit_groups",
        lambda *_args, **_kwargs: pytest.fail("legacy policy entered grouped branch"),
        raising=False,
    )
    records = [_record(3, "생존율 85%"), _record(7, "생존율 90%")]

    result = pipeline.run(pdf, extracted_records=records, static_result=_static(pdf))

    evaluations = _test_evaluations(result)
    assert calls == [3, 7]
    assert [(item.final_status, item.reason, item.source) for item in evaluations] == [
        (PASS_LABEL, "legacy-3", "legacy-source"),
        (PASS_LABEL, "legacy-7", "legacy-source"),
    ]
    assert "permit_group_count" not in result.metadata
    assert client.call_count == 0


def test_target_group_metadata_contains_no_absolute_permit_path_or_provider_reason(
    quiet_pipeline,
    tmp_path,
):
    pdf = tmp_path / "private" / "submission.pdf"
    _write_pdf(pdf)
    pipeline, store, _client = quiet_pipeline(tmp_path, TARGET_POLICY, _semantic_condition())

    result = pipeline.run(
        pdf,
        extracted_records=[_record(1, "예상 염기서열과 일치함")],
        static_result=_static(pdf),
    )

    serialized = repr(result.metadata["permit_group_audit"])
    assert str(tmp_path) not in serialized
    assert "LOT-A" not in serialized
    assert all(
        "batch" not in row
        for row in result.metadata["permit_group_audit"]
    )
    assert "provider text must not be persisted" not in serialized
    assert result.metadata["permit_paths"] == [Path(store.permit_pdf_paths[0]).name]
    assert result.metadata["resolved_permit_paths"] == []
    assert result.metadata["permit_llm_audit"] == [
        {
            "group_id": result.metadata["permit_group_audit"][0]["group_id"],
            "event": "group_response_parsed",
        }
    ]
    assert result.metadata["extract_dir"] is None
    assert result.metadata["run_workspace"] is None
    assert str(tmp_path) not in repr(result.metadata)
    assert Path(result.runtime_extract_dir).is_absolute()
    assert Path(result.runtime_workspace).is_absolute()


def test_tree_uses_record_position_when_order_idx_repeats():
    records = [
        replace(
            _record(1, "첫 행"),
            section_path=[{"number": "5.2.1", "title": "시험"}],
        ),
        replace(
            _record(1, "둘째 행"),
            section_path=[{"number": "5.2.1", "title": "시험"}],
        ),
    ]
    evaluations = [
        Evaluation(
            order_idx=1,
            record_position=0,
            record_type="test",
            test_name="생존율시험",
            result="첫 행",
            final_status=PASS_LABEL,
            comparison_completed=True,
        ),
        Evaluation(
            order_idx=1,
            record_position=1,
            record_type="test",
            test_name="생존율시험",
            result="둘째 행",
            final_status=FAIL_LABEL,
            comparison_completed=True,
        ),
    ]

    roots = build_document_tree(records, evaluations)
    leaves = [
        child
        for root in roots
        for child in root.children
        if child.node_type == "test"
    ]

    assert [leaf.evaluation.result for leaf in leaves] == ["첫 행", "둘째 행"]
    assert len({leaf.key for leaf in leaves}) == 2


def test_target_metadata_sanitizer_reduces_nested_absolute_paths(tmp_path):
    private = tmp_path / "private" / "source.pdf"

    sanitized = pipeline_module._sanitize_target_metadata(
        {
            "policy_audit": [
                {"evidence": [{"file": str(private), "quote": "근거"}]}
            ]
        }
    )

    assert sanitized["policy_audit"][0]["evidence"][0]["file"] == "source.pdf"
    assert str(tmp_path) not in repr(sanitized)


def test_target_runtime_extract_dir_supports_reuse_and_raw_record_loaders(
    quiet_pipeline,
    tmp_path,
):
    from sp_pdf_judger.manufacturing_info_validator import (
        _load_records_json_from_result,
    )
    from sp_pdf_judger.ui_html import _load_records_json_for_ui

    pdf = tmp_path / "runtime-path.pdf"
    _write_pdf(pdf)
    pipeline, _store, _client = quiet_pipeline(
        tmp_path,
        TARGET_POLICY,
        _numeric_condition(),
    )
    first = pipeline.run(
        pdf,
        extracted_records=[_record(1, "생존율 85%")],
        static_result=_static(pdf),
    )
    extract_dir = Path(first.runtime_extract_dir)
    raw_records = [{"record_type": "content", "diagram_data": {"nodes": [1]}}]
    (extract_dir / "05_records.json").write_text(
        json.dumps(raw_records, ensure_ascii=False),
        encoding="utf-8",
    )

    second = pipeline.run(
        pdf,
        extracted_records=first.extracted_records,
        static_result=first,
    )

    assert second.metadata["extract_dir"] is None
    assert second.metadata["extraction_reused"] is True
    assert Path(second.runtime_extract_dir) == extract_dir
    assert _load_records_json_for_ui(second) == raw_records
    assert _load_records_json_from_result(second) == raw_records


def test_evaluation_group_fields_are_additive_defaults():
    evaluation = Evaluation()
    assert evaluation.permit_group_id is None
    assert evaluation.permit_group_path is None
    assert evaluation.permit_batch is None
    assert evaluation.permit_group_evidence is None


def test_generic_method_rules_do_not_overwrite_grouped_authoritative_verdict():
    evaluation = Evaluation(
        record_type="test",
        test_name="무균시험",
        result="균의 발육이 확인되지 않음",
        test_period="2026.08.01 ~ 2026.08.02",
        final_status=PASS_LABEL,
        reason="허가서 그룹 판정",
        source="permit_group_deterministic",
        permit_group_id="group-1",
        permit_group_path="deterministic",
    )

    metadata = pipeline_module._apply_general_test_method_rules([evaluation])

    assert evaluation.final_status == PASS_LABEL
    assert evaluation.reason == "허가서 그룹 판정"
    assert evaluation.source == "permit_group_deterministic"
    assert metadata["applied_count"] == 0
