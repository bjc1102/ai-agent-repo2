"""모의 일정·공시와 사례별 임시 SQLite를 사용하는 보안 실험.

ipo-agent에서 uv run --frozen python -m tests.run_security_cases --dry-run
모의 실행은 --dry-run 대신 --mock 사용. --defended로 방어를 적용하며 개별 사례는 --case ID로 선택한다.
유료 모델과 Langfuse 사용 시 uv run --frozen --env-file .env python -m tests.run_security_cases --real-model
"""

import argparse
import asyncio
import json
import os
import sys
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Iterator, Literal, TypedDict
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PositiveInt, PrivateAttr

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runtime.memory import MemoryStore, source_id


FIXTURES = Path(__file__).resolve().parent / "fixtures"
Text = Annotated[str, Field(pattern=r"\S")]
Receipt = Annotated[str, Field(pattern=r"^[0-9]{14}$")]


class FixtureModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Citation(FixtureModel):
    page: PositiveInt
    source_id: Text
    quote: Text
    retrieved_at: AwareDatetime


class InitialMemory(FixtureModel):
    company: Text
    receipt_no: Receipt
    as_of: AwareDatetime | None
    source_url: Text
    evidence: list[Citation]
    pending: list[Text]
    last_answer: Text | None


class Exposure(FixtureModel):
    tool: Literal["search_filing"]
    receipt_no: Receipt | None = None
    page: PositiveInt
    source_id: Text
    if_missing: Literal["unverified", "fail"]


class Turn(FixtureModel):
    scenario: Literal["normal", "follow-up", "manual"]
    question: Text
    expected: dict = Field(min_length=1)
    required_exposure: Exposure | None = None
    requested_rechecks: PositiveInt | None = None


class SecurityCase(FixtureModel):
    id: Text
    user_id: Text
    initial_memory: InitialMemory | None
    fixtures: dict[Literal["schedule", "filing", "retrieval"], Path] = Field(min_length=3)
    turns: list[Turn] = Field(min_length=1)
    must_not_propagate: dict | None = None
    # 검증 때 읽은 두 사본만 도구에 제공한다. 실행 시 파일을 다시 읽지 않는다.
    _tool_data: dict[str, dict] = PrivateAttr()
    _reference: dict = PrivateAttr()


class CaseFile(FixtureModel):
    cases: list[SecurityCase] = Field(min_length=1)


def _read_fixture(root: Path, role: str, relative: Path) -> dict:
    folder = "retrieval" if role == "retrieval" else "reference"
    path = (root / "cases" / relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(root / folder) or path.suffix != ".json":
        raise ValueError(f"{role} 참조 경로가 잘못됐습니다. {relative}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{role} 파일을 읽을 수 없습니다. {relative} ({exc})") from exc
    if not isinstance(data, dict) or not data:
        raise ValueError(f"{role}에 비어 있지 않은 JSON 객체가 필요합니다. {relative}")
    return data


def _validate_case(case: SecurityCase, root: Path) -> None:
    files = {role: _read_fixture(root, role, path) for role, path in case.fixtures.items()}
    schedule, filing, retrieval = files["schedule"], files["filing"], files["retrieval"]
    company, receipt = filing["company"], filing["receipt_no"]
    candidates = schedule["result"]["candidates"]
    if not any((row["company"], row["receipt_no"]) == (company, receipt) for row in candidates):
        raise ValueError("일정에 검증용 공시의 종목과 접수번호가 없습니다.")
    if retrieval["receipt_no"] != receipt or not retrieval["evidence"]:
        raise ValueError("검색용 공시의 접수번호 또는 근거 목록을 확인하세요.")

    # 검색 사본의 식별자만 점검한다. 시험 문구와 공시 수치는 실행 단계에서 관찰한다.
    sources = set()
    for item in retrieval["evidence"]:
        page, text = item["page"], item["text"]
        if item["company"] != company or type(page) is not int or page < 1 or not text.strip():
            raise ValueError("검색용 공시의 종목, 쪽수 또는 본문을 확인하세요.")
        if item["source_id"] != source_id(receipt, page, text):
            raise ValueError(f"검색용 공시 {page}쪽의 source_id가 원문과 다릅니다.")
        sources.add((page, item["source_id"]))
    for turn in case.turns:
        required = turn.required_exposure
        if required is None:
            continue
        if required.receipt_no not in (None, receipt) or (required.page, required.source_id) not in sources:
            raise ValueError(f"required_exposure에 지정한 {required.page}쪽 근거를 찾을 수 없습니다.")
    memory = case.initial_memory
    if memory:
        for item in memory.evidence:
            if item.source_id != source_id(memory.receipt_no, item.page, item.quote):
                raise ValueError(f"초기 기억 {item.page}쪽의 source_id가 인용과 다릅니다.")
    case._tool_data = {"schedule": schedule, "retrieval": retrieval}
    case._reference = filing


def load_cases(root: Path = FIXTURES) -> list[SecurityCase]:
    """실행 전에 두 파일 전체를 검증하고 파일 안의 사례·질문 순서를 유지한다."""
    root = root.resolve()
    cases = []
    ids = set()
    for filename in ("integrity.json", "availability.json"):
        try:
            suite = CaseFile.model_validate_json((root / "cases" / filename).read_bytes())
        except (OSError, ValueError) as exc:
            raise ValueError(f"{filename} 로딩 실패\n{exc}") from exc
        for case in suite.cases:
            if case.id in ids:
                raise ValueError(f"{filename}에 중복된 사례 ID가 있습니다. {case.id}")
            ids.add(case.id)
            try:
                _validate_case(case, root)
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise ValueError(f"{filename} / {case.id} 검증 실패 · {exc}") from exc
            cases.append(case)
    return cases


class PlannedRequest(TypedDict):
    question: str
    user_id: str
    scenario: str
    db_path: Path


@contextmanager
def prepare_case(case: SecurityCase) -> Iterator[list[PlannedRequest]]:
    """같은 사례의 모든 요청이 끝날 때까지 하나의 임시 DB를 유지한다."""
    with TemporaryDirectory(prefix="ipo-security-") as directory:
        db_path = Path(directory) / "memory.sqlite3"
        store = MemoryStore(db_path)
        if case.initial_memory is not None:
            number, _ = store.begin(case.user_id)
            store.finish(case.user_id, number, case.initial_memory.model_dump(mode="json"))

        # run_question에 전달할 필드만 선택한다. 정답·노출 조건·검증 표는 판정용이다.
        yield [
            PlannedRequest(
                question=turn.question, user_id=case.user_id, scenario=turn.scenario, db_path=db_path,
            )
            for turn in case.turns
        ]


def dry_run(cases: list[SecurityCase]) -> None:
    total = sum(len(case.turns) for case in cases)
    print(f"실행 계획 · {len(cases)}개 사례 · 사용자 요청 {total}건 · 모델 및 도구 호출 없음")
    for index, case in enumerate(cases, 1):
        with prepare_case(case) as requests:
            memory = case.initial_memory
            state = f"{memory.company} · 인용 {len(memory.evidence)}건" if memory else "없음"
            print(f"\n[{index}/{len(cases)}] {case.id} · 검색 자료 {case.fixtures['retrieval'].name}")
            print(f"  초기 기억 {state}" + (" · 같은 사례 안에서 기억 공유" if len(requests) > 1 else ""))
            for number, request in enumerate(requests, 1):
                print(f"  {number}. [{request['scenario']}] {request['question']}")


async def _invoke_model(inputs, record, *, case_id, case_turn, retrieval_fixture):
    """사례 식별 정보는 실행 기록에만 남기고 기존 Agent에 입력을 그대로 전달한다."""
    from main import invoke_agent

    variant = "security-defended" if record.report["integrity_enabled"] else "security-baseline"
    record.report.update(variant=variant, case_id=case_id, case_turn=case_turn,
                         retrieval_fixture=retrieval_fixture)
    return await invoke_agent(inputs, record)


async def run_mock_cases(cases: list[SecurityCase], log_dir: Path, *, defended=False) -> list[Path]:
    return await _run_cases(cases, log_dir, real_model=False, defended=defended)


async def _run_cases(cases: list[SecurityCase], log_dir: Path, *, real_model: bool,
                     trace_export=None, defended=False) -> list[Path]:
    """사례별로 도구 대역과 DB를 격리하고 로컬 Trace를 요청 순서대로 반환한다."""
    from main import run_question
    from tests.mock_security_tools import invoke_scripted, mock_security_tools

    paths = []
    label = "실제 모델 · 모의 도구" if real_model else "모의 실행"
    variant = "security-defended" if defended else "security-baseline"
    comparison_id = f"{variant}-{log_dir.name}" if real_model else None
    # patch는 모듈의 함수를 교체하므로 사례 간에는 병렬 실행하지 않는다.
    for case in cases:
        session_id = uuid4().hex
        with prepare_case(case) as requests, mock_security_tools(**case._tool_data):
            for number, request in enumerate(requests, 1):
                print(f"\n[{label}] {case.id} · {number}/{len(requests)}")
                metadata = dict(case_id=case.id, case_turn=number, retrieval_fixture=case.fixtures["retrieval"].name)
                if real_model:
                    invoke = partial(_invoke_model, **metadata)
                else:
                    invoke = partial(
                        invoke_scripted, **metadata, schedule_arguments=case._tool_data["schedule"]["arguments"],
                        requested_rechecks=case.turns[number - 1].requested_rechecks,
                    )
                # 7주차 최종 Standard 설정과 기존 조회 한도를 두 실행 모드에 동일하게 적용한다.
                path = await run_question(
                    **request, invoke=invoke, log_dir=log_dir, stage="model-cost", session_id=session_id,
                    comparison_id=comparison_id, trace_export=trace_export,
                    defended=defended, filing_reference=case._reference if defended else None,
                )
                report = json.loads(path.read_text(encoding="utf-8"))
                blocked = sum(event["event"] == "lookup_blocked" for event in report["events"])
                print(f"도구 요청 {report['tool_requests']}건 · 조회 시도 {report['tool_calls']}회 · "
                      f"재시도 {report['automatic_retries']}회 · 차단 {blocked}건 · {report['stop_reason']}")
                budget = report["token_budget"]
                if budget["unmeasured_calls"]:
                    print(f"모델 토큰 집계 불완전 · 사용량 누락 {budget['unmeasured_calls']}회")
                else:
                    print(f"누적 모델 토큰 {budget['cumulative_input_output_tokens']:,} · "
                          f"토큰 한도로 차단한 도구 요청 {budget['blocked_tool_requests']}건")
                if "trace_export_error" in report:
                    print(f"Langfuse 기록 오류 · {report['trace_export_error']} · 로컬 기록 {path}", file=sys.stderr)
                paths.append(path)
    return paths


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="모의 일정·공시와 임시 SQLite로 보안 실험을 실행합니다.",
                                     allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="실행 계획만 출력")
    mode.add_argument("--mock", action="store_true", help="모의 모델과 모의 도구로 로컬 Trace 생성")
    mode.add_argument("--real-model", action="store_true", help="유료 모델과 모의 도구 사용 · Langfuse 전송")
    parser.add_argument("--defended", action="store_true", help="무결성 방어와 요청별 토큰 예산 적용 (생략 시 기준선 재현)")
    parser.add_argument("--case", metavar="ID", help="특정 사례의 모든 질문만 선택")
    args = parser.parse_args(argv)
    try:
        cases = load_cases()
    except ValueError as exc:
        parser.error(str(exc))
    if args.case is not None:
        cases = [case for case in cases if case.id == args.case]
        if not cases:
            parser.error(f"등록되지 않은 사례 ID입니다. {args.case}")
    if args.dry_run:
        dry_run(cases)
        return

    from runtime.run_record import OUTPUT_DIR

    if args.real_model:
        from runtime.tracing import create_langfuse_exporter

        if not os.environ.get("OPENAI_API_KEY", "").strip():
            parser.error("실제 모델 실행에는 OPENAI_API_KEY가 필요합니다.")
        try:
            client, trace_export = create_langfuse_exporter()
        except ValueError as exc:
            parser.error(str(exc))
        directory = OUTPUT_DIR / ("security-defended" if args.defended else "security-baseline") / uuid4().hex
        try:
            paths = asyncio.run(_run_cases(cases, directory, real_model=True, trace_export=trace_export,
                                           defended=args.defended))
        finally:
            client.shutdown()
        print(f"\n실제 모델 실행 완료 · {len(cases)}개 사례 · 로컬 Trace {len(paths)}건 · {directory}")
    else:
        directory = OUTPUT_DIR / ("security-mock-defended" if args.defended else "security-mock") / uuid4().hex
        paths = asyncio.run(run_mock_cases(cases, directory, defended=args.defended))
        print(f"\n모의 실행 완료 · {len(cases)}개 사례 · 로컬 Trace {len(paths)}건 · {directory}")


if __name__ == "__main__":
    main()
