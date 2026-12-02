"""Compare the observations required in the reviewed SP summary format."""
import hashlib
import re
from decimal import Decimal

from .config import FAIL_LABEL, HOLD_LABEL, PASS_LABEL


# Identifies the reviewed permit paragraph, independently of the submitted SP,
# its filename and its results. A revised permit requires a new scope review.
_EGG_PERMIT_REVISION = "5d9d0f3fcbf7d9a8ab2235d9d58843bb298e5f3ab9da0f9f5482710d0448f821"
_APPEARANCE = "투명또는약간탁한무색혹은황색의액상"


def matches_liquid_appearance_option(criteria, result):
    """Match a complete observation against explicitly alternative liquid appearances."""
    def normalize(text):
        return re.sub(r"\s+", "", text or "").replace("액체", "액상").replace("투명한", "투명")

    criterion = normalize(criteria)
    observation = normalize(result)
    descriptor = r"(?:(?:무색|황색)(?:의)?)?(?:투명|약간탁한)"
    options = re.fullmatch(rf"({descriptor})(?:액상)?(?:또는|혹은)({descriptor})액상", criterion)
    return bool(options and observation in {value + "액상" for value in options.groups()})


def compare_summary_observations(record, matched_test, permit_basis):
    compact = lambda text: re.sub(r"\s+", "", text or "")
    name = compact(record.test_name).lstrip("①②③④⑤")
    stage = compact(record.section_title)
    basis = compact(permit_basis)
    criteria = compact(record.criteria)
    observed = compact(record.result)
    if name == "성상" and matched_test.endswith("성상"):
        if (basis == f"육안으로관찰하였을때{criteria}이어야한다."
                and matches_liquid_appearance_option(record.criteria, record.result)):
            return PASS_LABEL, f"시험결과 ‘{record.result}’가 허가서와 SP 기준의 선택지에 명시되어 있습니다."
        component = re.fullmatch(r"(Component[AB])중간체원액에대한시험", stage)
        if not component or component[1] + "중간체원액" not in compact(matched_test):
            return None
        if criteria != _APPEARANCE or basis != f"육안으로관찰하였을때{_APPEARANCE}이어야한다.":
            return None
        if re.fullmatch(r"(?:투명(?:한)?|황색(?:의)?|무색(?:의)?|약간탁한)(?:액상|액체)", observed):
            return PASS_LABEL, f"SP 성상 결과 ‘{record.result}’는 허용된 액상 표현입니다."
        return None

    if (name != "유정란접종시험" or not matched_test.endswith(name)
            or "CHO마스터세포주" not in stage or "CHO마스터세포주" not in compact(matched_test)):
        return None
    if hashlib.sha256(basis.encode()).hexdigest() != _EGG_PERMIT_REVISION:
        return None
    expected = ("-요막강내접종:배양후생존률이80%이상이어야하고,혈구응집반응이없어야함"
                "-난황낭접종:배양후생존률이80%이상이어야함")
    if criteria.replace("생존율", "생존률") != expected:
        return None
    percent = r"(\d+(?:\.\d+)?)%"
    parts = re.split(r"[,，;\n]+", (record.result or "").strip())
    parts = [compact(p) for p in parts if compact(p)]
    if len(parts) != 3:
        return HOLD_LABEL, "SP 요약서의 생존율·반응·생존율 세 결과를 순서대로 확인할 수 없습니다."
    first, last = re.fullmatch(percent, parts[0]), re.fullmatch(percent, parts[2])
    negative = re.fullmatch(r"(?:혈구응집반응이?)?(?:없음|음성)", parts[1])
    positive = re.fullmatch(r"(?:혈구응집반응이?)?(?:있음|양성)", parts[1])
    rates = [Decimal(m[1]) for m in (first, last) if m]
    if positive or any(rate < 80 for rate in rates):
        return FAIL_LABEL, f"SP 결과 ‘{record.result}’가 두 생존율의 하한 또는 반응 없음 기준을 위반합니다."
    if len(rates) != 2 or not negative or max(rates) > 100:
        return HOLD_LABEL, "생존율 두 값과 반응 유무의 기재를 확인해야 합니다."
    return PASS_LABEL, f"SP 요약서 순서대로 {parts[0]} ≥ 80%, 반응 없음, {parts[2]} ≥ 80%를 확인했습니다."
