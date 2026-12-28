from threading import Barrier, Event
from types import SimpleNamespace as NS

import pytest

from sp_pdf_judger import review_parallel as parallel
from sp_pdf_judger import clova_transport as transport
from sp_review_jobs import ReviewJob


def engine():
    return NS(comparison_bases={}, permit_store="original",
              llm_client=NS(permit_audit=[], call_count=0, success_count=0, last_error=""))


def test_parallel_transport_preserves_context_and_document_order(monkeypatch, tmp_path):
    monkeypatch.setattr(parallel, "REVIEW_WORKERS", 2)
    monkeypatch.setattr(transport, "REVIEW_WORKERS", 2)
    job = ReviewJob("sample")
    ready = Barrier(2, timeout=3)
    second = Event()

    def create(**kwargs):
        ready.wait()
        if kwargs["index"] == 0:
            assert second.wait(3)
        else:
            second.set()
        return NS(headers={})

    api = NS(chat=NS(completions=NS(create=create)), base_url="mock-order")
    def run(worker, index):
        assert transport.response_cache_dir() == tmp_path
        assert worker.permit_store == "original"
        worker.permit_store = None
        transport.completion_with_backoff(api, {"model": "mock", "index": index})
        worker.llm_client.permit_audit.append(index)
        worker.llm_client.call_count += 1
        worker.llm_client.success_count += 1
        worker.comparison_bases[1] = [index]
        return index

    parent = engine()
    with transport.clova_request_context(job.progress, tmp_path):
        assert list(parallel.judge_ordered(parent, [0, 1], run, job.progress, parallel=True)) == [0, 1]
        assert transport.request_metrics()["http_attempts"] == 2
    assert parent.comparison_bases == {1: [0, 1]}
    assert parent.llm_client.permit_audit == [0, 1]
    assert parent.llm_client.success_count == parent.llm_client.call_count == 2
    assert parent.permit_store == "original"
    job.progress("엘리스 응답 대기 · 시도 1/3")
    assert job.snapshot()[0].startswith("시험 2/2 완료 · API 요청 2건")


def test_failure_does_not_publish_partial_results_or_start_remaining_queue(monkeypatch):
    monkeypatch.setattr(parallel, "REVIEW_WORKERS", 2)
    parent = engine()
    calls = []
    def fail(worker, index):
        calls.append(index)
        raise transport.ClovaServiceError("authentication", 401)
    with pytest.raises(transport.ClovaServiceError):
        list(parallel.judge_ordered(parent, range(100), fail, lambda _: None, parallel=True))
    assert 1 <= len(calls) <= 2
    assert not parent.comparison_bases
    assert not parent.llm_client.permit_audit


def test_reference_index_rebuilds_when_source_changes(monkeypatch, tmp_path):
    from sp_pdf_judger import rag
    source = tmp_path / "reference.json"
    source.write_text("[]", encoding="utf8")
    monkeypatch.setattr(rag, "UCUM_JSON_CANDIDATES", [source])
    monkeypatch.setattr(rag.UcumRagStore, "_load", lambda self: None)
    rag._reference_index.cache_clear()
    try:
        first = rag.reference_store(rag.UcumRagStore)
        assert rag.reference_store(rag.UcumRagStore) is first
        source.write_text("[1]", encoding="utf8")
        assert rag.reference_store(rag.UcumRagStore) is not first
    finally:
        rag._reference_index.cache_clear()
