"""Evidence-bound checks for the albumin SP format. Keep submitted strings intact."""
from decimal import Decimal
import re
from .policy_engine import norm
from .config import PASS_LABEL, FAIL_LABEL, HOLD_LABEL
from .rule_profile import albumin_profile


def stage(record):
    titles = [norm(x.get("title")) for x in record.section_path if isinstance(x, dict)]
    for title in reversed(titles):
        if title in {"원료혈장", "원획분", "최종원액", "완제의약품", "원료"}:
            return "원료혈장" if title == "원료" else title
    return ""


def selected_volume(records):
    volumes = []
    for r in records:
        if r.record_type != "content":
            continue
        for line in (r.content or "").splitlines():
            if not re.search(r"포장단위|용기형태", norm(line)):
                continue
            checked = re.findall(r"[■☑]([^□■☑\n]*)", norm(line))
            if len(checked) != 1:
                return None
            ml = re.findall(r"(\d+(?:\.\d+)?)(?:ml|밀리리터)", checked[0])
            if len(ml) != 1:
                return None
            volumes.append(Decimal(ml[0]))
    return volumes[0] if len(set(volumes)) == 1 else None


def particle(record, volume, pages, linked):
    name = norm(record.test_name)
    if not re.fullmatch(r"불용성미립자시험\(\d+μm\)", name):
        return
    criteria = norm(record.criteria)
    if not re.search(r"[□■☑]\d+ml,", criteria):
        return
    hold = HOLD_LABEL, "포장단위, 선택된 시험기준과 결과 단위를 확인해 주세요."
    choices = re.findall(r"[■☑]([^□■☑]+)", criteria)
    if len(choices) != 1 or volume is None:
        return hold
    selected = re.fullmatch(r"(\d+(?:\.\d+)?)ml,(\d+μm)이상[:：]≤(\d+(?:\.\d+)?)(ea/(?:ml|용기))", choices[0])
    value = re.fullmatch(r"(\d+(?:\.\d+)?)(ea/(?:ml|용기))", norm(record.result))
    if not selected or not value or selected[2] != name[name.index("(")+1:-1] or selected[4] != value[2]:
        return hold
    if Decimal(selected[1]) != volume:
        return FAIL_LABEL, f"포장단위 {volume} mL와 시험기준에서 선택한 {selected[1]} mL가 다릅니다."
    unit = "EA/mL" if value[2] == "ea/ml" else "EA/용기"
    limits = [Decimal(selected[3])]
    reason = f"{volume} mL 포장 · 결과 {record.result} · SP 기준 {limits[0]} {unit} 이하"
    if linked:
        matches = []
        for _, page, text in pages:
            for block in re.split(r"(?m)^\s*(?:\d+\.){3,}\s*", text):
                if not norm(block).startswith(name):
                    continue
                for line in block.splitlines():
                    m = re.fullmatch(r"(\d+)ml:(\d+μm)이상(\d+(?:\.\d+)?)(ea/(?:ml|용기))이하", norm(line))
                    if m and Decimal(m[1]) == volume and m[2] == selected[2] and m[4] == value[2]:
                        matches.append((page, Decimal(m[3])))
        if len(matches) != 1:
            return HOLD_LABEL, reason + ". 허가서에서 같은 용량과 입자 크기의 기준을 하나로 확정할 수 없습니다."
        page, limit = matches[0]
        limits.append(limit)
        reason += f" · 허가서 {page}쪽 기준 {limit} {unit} 이하"
        if limits[0] != limit:
            reason += ". 두 문서의 기준값이 다릅니다. 기준 일치 여부는 별도 확인이 필요합니다"
    if Decimal(value[1]) > min(limits):
        return FAIL_LABEL, reason + ". 결과가 적용 한도를 초과합니다."
    return PASS_LABEL, reason + ". 결과는 적용 한도 이내입니다."


def denominator_check(record, pages, linked):
    """Keep the denominator as part of the unit, never another threshold."""
    criterion = re.fullmatch(r"(\d+(?:\.\d+)?)(cfu/\d+ml)이하", norm(record.criteria))
    if not criterion:
        return
    value = re.fullmatch(r"(\d+(?:\.\d+)?)(cfu/\d+ml)", norm(record.result))
    if not value or value[2] != criterion[2]:
        return HOLD_LABEL, "시험결과와 기준의 단위 또는 기준 부피가 다릅니다."
    reason = f"결과 {record.result} · SP 기준 {record.criteria}"
    if linked:
        blocks = [(n, norm(b)) for _, n, text in pages
                  for b in re.split(r"(?m)^\s*(?:\d+\.){3,}\s*", text)
                  if norm(b).startswith(norm(record.test_name))]
        if len(blocks) != 1 or not blocks[0][1].endswith("따르며," + norm(record.criteria) + "이어야한다."):
            return HOLD_LABEL, reason + ". 허가서에서 동일한 시험과 기준을 확인할 수 없습니다."
        reason += f" · 허가서 {blocks[0][0]}쪽 기준 일치"
    if Decimal(value[1]) > Decimal(criterion[1]):
        return FAIL_LABEL, reason + ". 결과가 기준을 초과합니다."
    return PASS_LABEL, reason + ". 같은 기준 부피에서 결과가 한도 이내입니다."


def checked_total(record, pages, linked):
    """Compare the reported total only with the checked round, never table row IDs."""
    criteria = norm(record.criteria)
    if not re.search(r"[□■☑](?:tr|합)", criteria):
        return
    hold = HOLD_LABEL, "선택한 회차와 온도차 합계(TR)를 확인해 주세요."
    choices = re.findall(r"[■☑]([^□■☑]+)", criteria)
    if len(choices) != 1:
        return hold
    selected = re.fullmatch(r"tr(≤|<)(\d+(?:\.\d+)?)°c\((\d+)회\)", choices[0])
    observed = re.fullmatch(r"(?:tr:|합:?)(\d+(?:\.\d+)?)°c", norm(record.result))
    if not observed:
        return hold
    if selected:
        operator, threshold, number = selected.groups()
    else:
        korean = re.fullmatch(r"합(\d+(?:\.\d+)?)°c(이하|미만)\((\d+)회\)", choices[0])
        if not korean:
            return hold
        operator = "≤" if korean[2] == "이하" else "<"
        threshold, number = korean[1], korean[3]
    table = getattr(record, "result_table", None)
    if table:
        rows = table.get("rows", [])
        values, totals = [], []
        for row in rows:
            for key, value in row.items():
                if norm(key) not in {"온도차(°c)", "온도차의합(°c)"} or norm(value) in {"", "n/a"}:
                    continue
                m = re.fullmatch(r"(-?\d+(?:\.\d+)?)°c", norm(value))
                if not m:
                    return hold
                (totals if "합" in key else values).append(Decimal(m[1]))
        if not values or totals != [sum(values)] or totals[0] != Decimal(observed[1]):
            return HOLD_LABEL, "표의 온도차, 합계와 기재된 시험결과를 대조해 주세요."
    reason = f"{number}회 기준 온도차 합 {operator} {threshold} ℃, 시험결과 {record.result}"
    if linked:
        blocks = [(n, norm(b)) for _, n, text in pages
                  for b in re.split(r"(?m)^\s*(?:\d+\.){3,}\s*", text)
                  if norm(b).startswith(norm(record.test_name))]
        pattern = rf"(?<!\d){number}회:tr(≤|<)(\d+(?:\.\d+)?)°c"
        matches = []
        for _, block in blocks:
            matches.extend(re.findall(pattern, block))
            for value, op in re.findall(rf"(?<!\d){number}회:합(\d+(?:\.\d+)?)°c(이하|미만)", block):
                matches.append(("≤" if op == "이하" else "<", value))
        if len(blocks) != 1 or len(matches) != 1 or matches[0][0] != operator or Decimal(matches[0][1]) != Decimal(threshold):
            return HOLD_LABEL, reason + ". 허가서에서 같은 회차의 기준을 확인할 수 없습니다."
        reason += f" · 허가서 {blocks[0][0]}쪽 기준 일치"
    value, limit = Decimal(observed[1]), Decimal(threshold)
    ok = value <= limit if operator == "≤" else value < limit
    return (PASS_LABEL if ok else FAIL_LABEL), reason + (". 기준을 충족합니다." if ok else ". 기준을 충족하지 않습니다.")


def permit_clause(record, pages):
    """Match a numbered test within its parent stage and supplier role."""
    section = stage(record)
    titles = {norm(x.get("title")) for x in record.section_path if isinstance(x, dict)}
    name = norm(record.test_name)
    if norm(getattr(record, "raw_text", "")).startswith("안정화제함량시험"):
        name = f"안정화제함량시험({name})"
    headings = {}
    matches = []
    for _, page, text in pages:
        blocks = re.split(r"(?m)^[ \t]*(\d+(?:\.\d+)+)\.[ \t]+", text)
        for number, block in zip(blocks[1::2], blocks[2::2]):
            title, _, body = block.strip().partition("\n")
            headings[number] = norm(title)
            if headings[number] != name:
                continue
            parent = number.rsplit(".", 1)[0]
            if headings.get(parent.rsplit(".", 1)[0]) != section:
                continue
            heading = headings.get(parent, "")
            if section == "원획분":
                if heading not in {"시험(수입사)", "시험(제조사)"} or heading not in titles:
                    continue
            elif heading != section + "에대한시험":
                continue
            matches.append((page, norm(body).partition("따르며,")[2]))
    return matches[0] if len(matches) == 1 else None


def compare_numeric(record, pages, linked):
    """Only accept complete scalar expressions with identical units and qualifiers."""
    criterion = norm(record.criteria)
    number = r"\d+(?:\.\d+)?"
    unit = r"(?:%|eu/ml|iu/ml|μg/l|mmol/gprotein)?"
    prefix = r"(?:총단백질함량의|표시량(?:\(알부민함량\))?의|트리머\(trimer\)이상의알부민중합물분획의면적은총면적의)?"
    interval = re.fullmatch(prefix + rf"({number})(%?)~({number})(%?)", criterion)
    limit = re.fullmatch(prefix + rf"({number})({unit})(이상|이하|미만|초과)", criterion)
    if not interval and not limit:
        return
    observed = re.fullmatch(rf"({number})({unit})", norm(record.result))
    if interval and (interval[2] != interval[4] or Decimal(interval[1]) > Decimal(interval[3])):
        return HOLD_LABEL, "시험기준 범위와 단위를 확인해 주세요."
    if not observed or observed[2] != (interval or limit)[2]:
        return HOLD_LABEL, "결과 수치 또는 단위를 시험기준과 대조할 수 없습니다."
    value = Decimal(observed[1])
    if interval:
        ok = Decimal(interval[1]) <= value <= Decimal(interval[3])
    else:
        bound = Decimal(limit[1])
        ok = {"이상": value >= bound, "이하": value <= bound,
              "미만": value < bound, "초과": value > bound}[limit[3]]
    reason = f"시험결과 {record.result} · SP 기준 {record.criteria}"
    if linked:
        clause = permit_clause(record, pages)
        expected = ("ph는" if norm(record.test_name) == "ph측정시험" else "") + criterion
        if not clause or clause[1] != expected + "이어야한다.":
            if not ok:
                return FAIL_LABEL, reason + ". SP 기준을 벗어났습니다. 허가서 기준은 별도 확인이 필요합니다."
            return HOLD_LABEL, reason + ". 같은 단계의 허가서 기준과 일치하는지 확인해 주세요."
        reason += f" · 허가서 {clause[0]}쪽 기준 일치"
    return (PASS_LABEL if ok else FAIL_LABEL), reason + (". 기준을 충족합니다." if ok else ". 기준을 벗어났습니다.")


def compare_compound(record, pages, linked):
    name, criterion, value = map(norm, (record.test_name, record.criteria, record.result))
    clause = permit_clause(record, pages) if linked else None
    reason = f"시험결과 ‘{record.result}’ · SP 기준 ‘{record.criteria}’"
    if clause:
        reason += f" · 허가서 {clause[0]}쪽"
    if name == "나트륨함량시험":
        spec = re.fullmatch(r"(\d+(?:\.\d+)?)mmol/l이하이며,표시량의(\d+(?:\.\d+)?)%~(\d+(?:\.\d+)?)%", criterion)
        if not spec:
            return
        result = re.fullmatch(r"(\d+(?:\.\d+)?)mmol/l,(\d+(?:\.\d+)?)%", value)
        if not result:
            return HOLD_LABEL, reason + ". 농도와 표시량 대비 백분율을 모두 확인해 주세요."
        maximum, lo, hi = map(Decimal, spec.groups())
        amount, ratio = map(Decimal, result.groups())
        if lo > hi:
            return HOLD_LABEL, reason + ". 백분율 범위를 확인해 주세요."
        if amount > maximum or not lo <= ratio <= hi:
            return FAIL_LABEL, reason + ". 농도 또는 백분율이 SP 기준을 벗어났습니다."
        if linked:
            ref = re.search(r"표시량\((\d+(?:\.\d+)?)mmol/l\)", clause[1]) if clause else None
            if not ref or clause[1].replace(ref[0], "표시량", 1) != criterion + "이어야한다.":
                return HOLD_LABEL, reason + ". 허가서의 두 조건을 확인해 주세요."
            base = Decimal(ref[1])
            if not base or round(amount * 100 / base, -ratio.as_tuple().exponent) != ratio:
                return HOLD_LABEL, reason + ". 허가서 표시량으로 계산한 백분율과 결과를 대조해 주세요."
        return PASS_LABEL, reason + ". 농도와 백분율이 모두 기준 이내입니다."

    if name == "성상시험" and "투명한액" in criterion and value in {"담황색", "황색", "연녹색", "거의무색"} and value in criterion:
        return HOLD_LABEL, reason + ". 색상은 일치하지만 결과에 투명 여부가 기재되지 않았습니다."
    if linked and not clause:
        return
    # Only whole statements can match. Never infer compliance from a substring.
    def canonical(text):
        return (text.removesuffix(".").replace("되어서는", "되어선")
                .replace("안된다", "안됨").replace("이어야한다", "")
                .replace("될수있다", "될수있음").replace("가온전·후", "가온전,후")
                .replace("육안으로관찰하였을때", "육안관찰시")
                .replace("변함이없어야한다", "변함없음").replace("없어야한다", "없어야함"))
    if linked and canonical(clause[1]) != canonical(criterion):
        return
    allowed = {
        ("무균시험", "균이확인되어선안됨"): {"무균", "균성장없음", "균이확인되지않음", "불검출"},
        ("열안정성시험", "육안관찰시가온전,후검체의성상은변함없음"): {"가온전,후성상변화없음"},
        ("주사제의실용량시험", "표시량이상"): {"표시량이상분출됨", "표시량이상"},
        ("불용성이물시험", "불용성이물이없어야함"): {"맑고깨끗하며불용성이물이없음", "불용성이물없음"},
    }
    if canonical(value) in allowed.get((name, canonical(criterion)), ()):
        return PASS_LABEL, reason + ". 결과가 해당 조건을 충족합니다."
    if name == "확인시험" and criterion and value == "적합" and linked:
        return PASS_LABEL, reason + ". 문서에 해당 시험의 결과가 적합으로 명시됐습니다."


def apply_checks(ctx, evaluations, linked, findings, primary):
    if not albumin_profile(ctx.product):
        return
    if linked and (not any(f.rule_id == "R23" and f.status == "PASS" for f in findings)
                   or len({doc for doc, _, _ in ctx.permit_pages}) != 1
                   or not any("제품명" + norm(ctx.product) in norm(text) for _, _, text in ctx.permit_pages)):
        return
    volume = selected_volume(ctx.records)
    rows = {}
    for record in ctx.records:
        if record.record_type == "test":
            # Duplicate IDs cannot safely identify which test was evaluated.
            rows[record.order_idx] = record if record.order_idx not in rows else None
    for ev in evaluations:
        r = rows.get(ev.order_idx)
        if not r or r.ocr_suspect or ev.lot_judgements or r.test_name != ev.test_name:
            continue
        verdict = None
        if stage(r) == "완제의약품":
            verdict = particle(r, volume, ctx.permit_pages, linked)
            if norm(r.test_name) == "발열성물질시험":
                verdict = checked_total(r, ctx.permit_pages, linked)
        elif stage(r) == "원획분":
            verdict = denominator_check(r, ctx.permit_pages, linked)
        if not verdict and stage(r) in {"원획분", "최종원액", "완제의약품"} and not getattr(r, "result_table", None):
            verdict = (compare_numeric(r, ctx.permit_pages, linked)
                       or compare_compound(r, ctx.permit_pages, linked))
        # A generic parser can count unchecked rows or a denominator as
        # extra limits. Retain separate negative permit evidence if present.
        if linked and verdict and ev.final_status == FAIL_LABEL and verdict[0] != FAIL_LABEL:
            ev.reason = (ev.reason or "") + " 별도 수치 대조 결과는 다음과 같습니다. " + verdict[1]
            continue
        if verdict:
            ev.final_status, ev.reason = verdict
            ev.comparison_completed = ev.final_status != HOLD_LABEL
            ev.source = ev.comparator = "albumin_document_check"
            ev.normalized_criteria, ev.normalized_result = r.criteria, r.result
        elif ev.final_status == HOLD_LABEL:
            if stage(r) == "원료혈장":
                ev.reason = (ev.reason or "") + " 원료혈장 시험성적서(CoA)에 해당 시험의 기준과 대조할 근거가 있는지 확인해 주세요."
            elif linked and r.criteria and r.result:
                # Keep the permit hold. An SP-only result is limited to the
                # submitted criterion, never evidence of permit compliance.
                local = primary(r)
                if local.final_status in {PASS_LABEL, FAIL_LABEL} and not local.lot_judgements:
                    status = "충족" if local.final_status == PASS_LABEL else "불충족"
                    ev.reason = f"SP 기재 기준과 결과 비교는 {status}입니다. 허가서 대조는 보류했습니다. " + (ev.reason or "")
