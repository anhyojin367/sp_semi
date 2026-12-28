"""Concurrent independent tests with document-order evidence and audit trails."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context
from copy import copy
from time import monotonic

from .clova_transport import REVIEW_WORKERS, request_metrics


def _isolated(engine, record, judge):
    # Primary judgement temporarily clears permit and model references.
    # Share read-only indexes and the HTTP pool, never mutable judge state.
    worker = copy(engine)
    worker.comparison_bases = {}
    client = worker.llm_client = copy(engine.llm_client)
    client.permit_audit = []
    client.call_count = client.success_count = 0
    client.last_error = ""
    result = judge(worker, record)
    return result, worker.comparison_bases, client


def judge_ordered(engine, records, judge, progress, *, parallel):
    total = len(records)
    workers = min(REVIEW_WORKERS if parallel else 1, total)
    start = monotonic()
    if workers <= 1:
        for index, record in enumerate(records, 1):
            progress(f"시험 {index}/{total} · {record.section_title or ''} · {record.test_name or ''}")
            yield judge(engine, record)
        return

    def report(done):
        metrics = request_metrics()
        progress(f"시험 {done}/{total} 완료 · API 요청 {metrics['http_attempts']}건"
                 f" · 재시도 {metrics['retries']}건 · 저장 응답 {metrics['cache_hits']}건")

    report(0)
    results = [None] * total
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sp-test") as pool:
        pending = {}
        submitted = completed = 0
        while completed < total:
            while len(pending) < workers and submitted < total:
                future = pool.submit(copy_context().run, _isolated, engine, records[submitted], judge)
                pending[future] = submitted
                submitted += 1
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            # Raise before scheduling more work or publishing partial results.
            for future in finished:
                results[pending.pop(future)] = future.result()
                completed += 1
            report(completed)

    print(f"[SP_TESTS] count={total} workers={workers} seconds={monotonic()-start:.2f}"
          f" metrics={request_metrics()}", flush=True)
    parent = engine.llm_client
    for result, bases, client in results:
        for key, entries in bases.items():
            engine.comparison_bases.setdefault(key, []).extend(entries)
        parent.permit_audit.extend(client.permit_audit)
        parent.call_count += client.call_count
        parent.success_count += client.success_count
        if client.last_error:
            parent.last_error = client.last_error
        yield result
