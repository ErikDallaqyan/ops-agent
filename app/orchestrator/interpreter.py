from pathlib import Path

from app.config import config
from app.llm import ask, parse_json_block
from app.prompts import INTERPRETER_SYSTEM_PROMPT
from app.models import Action, ActionType, OrchestrationResult


def _call_llm(command: str, history: list[dict] | None = None) -> str:
    system_prompt = INTERPRETER_SYSTEM_PROMPT.replace("{home}", str(Path.home()))
    messages = [{"role": "system", "content": system_prompt}]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": command})
    return ask(
        model=config.demo_model,
        messages=messages,
    )


def _parse_actions(raw: str) -> list[Action]:
    data = parse_json_block(raw)
    if isinstance(data, dict):
        data = data.get("actions", [])
    actions = []
    for item in data:
        try:
            action_type = ActionType(item["type"])
        except ValueError:
            raise ValueError(f"Unknown action type '{item.get('type')}' — valid types: {[t.value for t in ActionType]}")
        target = item.get("target", "")
        actions.append(Action(type=action_type, target=target))
    return actions


def interpret(command: str, history: list[dict] | None = None) -> OrchestrationResult:
    try:
        raw = _call_llm(command, history)
        try:
            actions = _parse_actions(raw)
        except Exception:
            if raw.strip().startswith(("{", "[")):
                actions = []
            else:
                actions = [Action(type=ActionType.CHAT, target=raw)]
        return OrchestrationResult(command=command, actions=actions, success=True, raw_response=raw)
    except Exception as e:
        return OrchestrationResult(command=command, actions=[], success=False, error=f"[{type(e).__name__}] {e}")
