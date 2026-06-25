import json

from app.config import config
from app.llm import ask
from app.prompts import INTERPRETER_SYSTEM_PROMPT, INTERPRETER_USER_PROMPT
from app.models import Action, ActionType, OrchestrationResult


def _call_llm(command: str) -> str:
    return ask(
        model=config.demo_model,
        system=INTERPRETER_SYSTEM_PROMPT,
        user=INTERPRETER_USER_PROMPT.format(command=command),
    )


def _parse_actions(raw: str) -> list[Action]:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()
    brace = raw.find("{")
    if brace == -1:
        raise ValueError("No JSON object found")
    raw = raw[brace:]
    close = raw.rfind("}")
    if close == -1:
        raise ValueError("No closing brace found")
    raw = raw[:close + 1]
    data = json.loads(raw)
    if isinstance(data, dict):
        data = data.get("actions", [])
    actions = []
    for item in data:
        action_type = ActionType(item["type"])
        target = item.get("target", "")
        actions.append(Action(type=action_type, target=target))
    return actions


def interpret(command: str) -> OrchestrationResult:
    try:
        raw = _call_llm(command)
        actions = _parse_actions(raw)
        return OrchestrationResult(command=command, actions=actions, success=True)
    except Exception as e:
        return OrchestrationResult(command=command, actions=[], success=False, error=str(e))
