from app.config import config
from app.llm import ask, parse_json_block
from app.prompts import ANALYZER_SYSTEM_PROMPT, ANALYZER_USER_PROMPT
from app.models import Analysis, RunResult


def _call_llm(output: str) -> str:
    return ask(
        model=config.core_model,
        messages=[
            {"role": "system", "content": ANALYZER_SYSTEM_PROMPT},
            {"role": "user", "content": ANALYZER_USER_PROMPT.format(output=output)},
        ],
    )


def _parse_analysis(raw: str) -> Analysis:
    data = parse_json_block(raw)
    return Analysis(
        summary=data.get("summary", ""),
        failed_tests=data.get("failed_tests", []),
        failure_reasons=data.get("failure_reasons", []),
        investigation_steps=data.get("investigation_steps", []),
        raw_analysis=raw,
        passed=data.get("passed", False),
    )


def analyze(run: RunResult) -> Analysis | None:
    combined = f"STDOUT:\n{run.stdout}\n\nSTDERR:\n{run.stderr}"
    if not combined.strip():
        return Analysis(
            summary="No output to analyze.",
            failed_tests=[],
            failure_reasons=[],
            investigation_steps=[],
            raw_analysis="",
            passed=True,
        )

    try:
        raw = _call_llm(combined)
        return _parse_analysis(raw)
    except Exception as e:
        return None
