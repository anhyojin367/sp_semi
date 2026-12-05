"""Evidence limits and cross-references for a submission without a permit."""
import re
from decimal import Decimal
from .config import FAIL_LABEL, HOLD_LABEL
from .schemas import Evaluation
from .table_values import field_values


def compact(value):
    return re.sub(r"\s+", "", value or "")


def missing_basis(value):
    criterion = compact(value).strip(".。")
    return criterion in {"", "기준미기재", "해당없음", "-", "—"} or bool(re.fullmatch(
        r"(?:품목)?(?:허가서|허가사항|허가조건|승인사항|별도기준|기준서|허가기준)"
        r"(?:의|상)?(?:시험)?(?:기준|규격)?(?:을|를|에|과|와)?"
        r"(?:따름|따른다|따를것|따라야함|준함|참조|참고|확인필요|적합(?:할것|해야함|하여야한다)?|일치해야함)?",
        criterion,
    ))


def check_partial_limit(ev):
    """One measured quantity may establish a violation but cannot prove a separate percent condition."""
    criterion = re.fullmatch(r"(\d+(?:\.\d+)?)([A-Za-zµμ/]+)이하이며,?표시량의"
                             r"\d+(?:\.\d+)?%?[~～]\d+(?:\.\d+)?%", compact(ev.criteria))
    result = re.fullmatch(r"(\d+(?:\.\d+)?)([A-Za-zµμ/]+)", compact(ev.result))
    if not criterion or not result or criterion[2] != result[2] or ev.lot_judgements:
        return
    exceeded = Decimal(result[1]) > Decimal(criterion[1])
    ev.final_status = FAIL_LABEL if exceeded else HOLD_LABEL
    ev.comparison_completed = exceeded
    ev.source = "sp_partial_limit"
    limit = f"{criterion[1]} {criterion[2]}"
    ev.reason = (f"결과 {ev.result}가 상한 {limit}을 초과합니다." if exceeded else
                 f"결과 {ev.result}는 상한 {limit} 이내입니다. 표시량 대비 비율을 확인할 근거가 부족해 보류합니다.")


def restrict_unsubstantiated(evaluations):
    for ev in evaluations:
        check_partial_limit(ev)
        na = compact(ev.result) == "해당없음"
        if not na and not missing_basis(ev.criteria):
            continue
        reason = "SP에 독립적으로 비교할 시험기준이 없습니다. 허가서 또는 기준 원문을 확인해 주세요."
        if na:
            reason = "원문에 ‘해당 없음’으로 기재되어 있습니다. 이 항목의 적용 여부를 확인해 주세요."
        ev.final_status, ev.reason = HOLD_LABEL, reason
        ev.comparison_completed = False
        ev.source = "sp_missing_basis"
        ev.normalized_criteria = None
        for row in ev.lot_judgements or []:
            row.update(status=HOLD_LABEL, reason=reason, source=ev.source)


def document_checks(records, start):
    checks = []

    def add(title, reason, pages, status=HOLD_LABEL):
        refs = ", ".join(f"{p}쪽" for p in sorted(set(pages)))
        checks.append(Evaluation(order_idx=start + len(checks), record_type="structural_validation",
            section_title="SP 문서 내부 대조", test_name=title, result=reason,
            reason=f"{reason} (PDF {refs})", final_status=status, source="sp_document",
            comparison_completed=status == FAIL_LABEL, page_start=min(pages), page_end=max(pages)))

    sites = {}
    batches = {}
    contents = [r for r in records if r.record_type == "content"]
    for r in contents:
        if "table_parse_warning" in (r.source_types or []):
            add(f"{r.section_number or ''} 표 확인 필요", "표의 열과 결과를 확실하게 연결할 수 없어 표 전체를 보류했습니다. 해당 항목의 원문을 확인해 주세요.", [r.page_start])
        for line in (r.content or "").splitlines():
            cells = [c.strip() for c in line.split("|")]
            if len(cells) != 4 or not cells[-1]:
                continue
            stage = compact(cells[1] or cells[0])
            if compact(cells[2]) == "제조원":
                sites.setdefault(stage, []).append((cells[3], r.page_start))
            elif compact(cells[2]) == "제조번호":
                batches.setdefault(stage, []).append((cells[3], r.page_start))
    for r in contents:
        titles = [compact(p.get("title")) for p in r.section_path or [] if isinstance(p, dict)]
        stage = next((t for t in reversed(titles) if t not in {"정보", "일반정보", "제조정보"}), "")
        values = field_values(r.content or "", "제조원") + field_values(r.content or "", stage + " 제조원")
        for value in dict.fromkeys(values):
            for site, page in sites.get(stage, []):
                if value and compact(site) != compact(value):
                    add(f"{stage} 제조원 표기 확인", f"요약의 ‘{site}’와 본문의 ‘{value}’ 표기가 다릅니다. 공장명과 주소가 같은 제조소를 가리키는지 확인해 주세요.", [page, r.page_start])
        for name, entries in batches.items():
            for value in field_values(r.content or "", "사용된 " + name):
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value):
                    continue
                if (len(entries) == 1 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", entries[0][0])
                        and compact(entries[0][0]) != compact(value)):
                    expected, page = entries[0]
                    add(f"{name} 제조번호 참조 불일치", f"요약의 제조번호 ‘{expected}’와 본문의 사용 번호 ‘{value}’가 다릅니다.", [page, r.page_start], FAIL_LABEL)
    return checks
