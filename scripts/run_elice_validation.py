"""Run the two-document Elice validation on the operator's Windows PC."""
from datetime import datetime
import argparse
import os
import json
import re
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sp_pdf_judger.config import USE_ELICE
from sp_pdf_judger.llm import ClovaJudgeClient
from sp_pdf_judger.clova_client import request_structured_response
from sp_pdf_judger.clova_transport import ClovaServiceError
from sp_pdf_judger.permit_llm_protocol import GroundedPermitResponse


def save_probe_error(error, judge):
    """Only used before any document is loaded. Never log SDK request objects or headers."""
    cause = error.__cause__ or error
    body = getattr(cause, "body", None)
    detail = body.get("error", body) if isinstance(body, dict) else body
    message = (detail.get("message") or detail.get("detail") or detail.get("reason")) if isinstance(detail, dict) else detail
    if not isinstance(message, str):
        message = "상세 메시지 미제공"
    message = message.replace(judge.api_key, "[redacted]")
    message = re.sub(r'(?i)Bearer\s+[^\s"]+|eyJ[\w.-]{15,}', '[redacted]', message)
    directory = ROOT / ".local_validation" / "elice_live"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "last_preflight_error.json"
    path.write_text(json.dumps({"time": datetime.now().isoformat(), "http": getattr(cause, "status_code", None),
                                "model": judge.model, "max_completion_tokens": min(judge.max_completion_tokens, 2000),
                                "message": message[:700]},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    print("진단 기록:", path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe-only", action="store_true", help="Check the API with a synthetic message only")
    args = parser.parse_args()
    judge = ClovaJudgeClient()
    endpoint = urlparse(judge.base_url)
    if not (USE_ELICE and judge.api_key and endpoint.scheme == "https"
            and endpoint.hostname == "mlapi.run" and judge.model == "openai/gpt-6.2-astra"):
        print("설정 확인 필요: .env의 ELICE_API_KEY와 ELICE_BASE_URL을 확인하세요.")
        return 1
    if not judge.enabled:
        if "socksio" in judge.last_error:
            print("엘리스 요청 전 연결 준비 실패: 현재 프록시에 필요한 socksio가 설치되지 않았습니다.")
        else:
            print("엘리스 요청 전 연결 준비 실패: 실행 환경의 OpenAI SDK와 프록시 설정을 확인하세요.")
        return 1
    print("엘리스 연결 확인 중 · 문서 전송 전", flush=True)
    try:
        os.environ["SP_FRESH_VALIDATION"] = "1"
        probe = request_structured_response(
            client=judge.client.with_options(timeout=30, max_retries=0),
            model=judge.model, response_model=GroundedPermitResponse,
            prompt='Return permit_match_status="not_found", candidate_id=null, reason="연결 확인", clauses=[].',
            max_completion_tokens=judge.max_completion_tokens,
        )
    except ClovaServiceError as error:
        save_probe_error(error, judge)
        print(f"검수 형식 연결 확인 실패 · {error}")
        return 1
    except Exception as error:
        status = getattr(error, "status_code", None)
        if status in {401, 403}:
            reason = "키 인증 또는 기관의 모델 접근 권한을 확인하세요."
        elif status == 429:
            reason = "서버리스 사용 한도 및 기관의 이용 현황을 확인하세요."
        elif status:
            reason = "엘리스가 요청을 거절했습니다. HTTP 상태를 확인하세요."
        else:
            reason = "서버 응답을 받지 못했습니다. 네트워크와 접속 주소를 확인하세요."
        print(f"연결 확인 실패 · {type(error).__name__} · HTTP {status or '-'} · {reason}")
        return 1
    if probe.permit_match_status != "not_found" or probe.candidate_id is not None or probe.clauses:
        print("연결됐지만 모의 판정 값이 기대값과 달라 검증을 중단했습니다.")
        return 1
    if args.probe_only:
        print("엘리스 연결 및 구조화 응답 확인 완료 · 문서 전송 0건")
        return 0
    output = ROOT / ".local_validation" / "elice_live" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    print(f"연결 성공 · D00, D06 새 검증 시작\n결과 위치: {output}", flush=True)
    cmd = [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "validate_corpus.py"),
           "--live", "--cases", "D00", "D06", "--output-dir", str(output)]
    code = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "SP_FRESH_VALIDATION": "1"}).returncode
    print("두 문서 검증 통과" if code == 0 else "검증 미완료 또는 기대 판정 불일치", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
