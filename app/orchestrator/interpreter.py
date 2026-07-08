import re

from langchain_core.messages import AIMessage, ToolMessage

from app.agent import run_agent
from app.session import SessionState
from app.models import Action, ActionType, OrchestrationResult


_TOOL_NAMES = "|".join([
    "run_local", "confirm", "run_remote", "run_vm",
    "calc", "open_app", "search_browser",
    "type", "press", "wait",
])

_TOOL_CALL_RE = re.compile(
    r'(?:'
    r'["\']name["\']\s*:\s*["\'](?:' + _TOOL_NAMES + r')["\']'
    r'|__arg\d+\s*='
    r'|\b(?:' + _TOOL_NAMES + r')\s*\(\s*["\']'
    r'|^[a-z_]+\s+__arg\d+'
    r'|<function=\w+>.*?</function>'
    r'|</?tool_call>'
    r'|</?parameter>'
    r')',
    re.MULTILINE | re.DOTALL,
)

_TOOL_TAG_STRIP_RE = re.compile(
    r'\s*<function=\w+>.*?</function>\s*|\s*</?tool_call>\s*|\s*</?parameter[^>]*>\s*',
    re.DOTALL,
)

_SPACE_COLLAPSE_RE = re.compile(r'  +')

_SHELL_PROMPT_RE = re.compile(
    r'\n[\w@:~/.\-]+(?:\s+[\w@:~/.\-]+)?\s*[\$#%]\s*$',
)


def strip_non_english_prefix(text: str) -> str:
    if not text:
        return text
    has_thai = any(0x0E00 <= ord(c) <= 0x0E7F for c in text[:300])
    if not has_thai:
        return text.strip()
    m = re.search(r'(?:^|\n)\s*([A-Z][A-Za-z0-9\'\"].*)$', text, re.DOTALL)
    if m:
        return m.group(1).strip()
    m = re.search(r'(?:^|\n)\s*([A-Z])', text)
    if m:
        text = text[m.start(1):].strip()
    return text.strip()


def strip_shell_prompt(text: str) -> str:
    text = text.rstrip()
    text = _SHELL_PROMPT_RE.sub('', text)
    return text.strip()


def strip_tool_call_tags(text: str) -> str:
    text = _TOOL_TAG_STRIP_RE.sub(' ', text)
    text = _SPACE_COLLAPSE_RE.sub(' ', text)
    return text


def is_tool_call(content: str) -> bool:
    return bool(_TOOL_CALL_RE.search(content))


def _extract_from_messages(messages: list) -> tuple[list[Action], list[str]]:
    tool_outputs = []
    final_chat = None
    for msg in messages:
        if isinstance(msg, ToolMessage):
            tool_outputs.append(msg.content)
        elif isinstance(msg, AIMessage) and msg.content:
            tc = getattr(msg, "tool_calls", None) or []
            cleaned = strip_tool_call_tags(msg.content)
            if not tc and cleaned:
                final_chat = cleaned
    actions = []
    if final_chat:
        actions.append(Action(type=ActionType.CHAT, target=final_chat))
    elif tool_outputs:
        actions.append(Action(type=ActionType.CHAT, target="(tool output, no chat response)"))
    return actions, tool_outputs


def interpret(command: str, history: list[dict] | None = None,
              session: SessionState | None = None) -> OrchestrationResult:
    try:
        result = run_agent(command, history, session)
        messages = result.get("messages", [])
        actions, tool_outputs = _extract_from_messages(messages)
        chat_text = actions[0].target if actions else ""
        if not actions and not tool_outputs:
            return OrchestrationResult(
                command=command,
                actions=[],
                success=True,
                raw_response="",
                tool_outputs=[],
            )

        return OrchestrationResult(
            command=command,
            actions=actions,
            success=True,
            raw_response=chat_text,
            tool_outputs=tool_outputs,
        )
    except Exception as e:
        return OrchestrationResult(
            command=command,
            actions=[],
            success=False,
            error=f"[{type(e).__name__}] {e}",
            raw_response=str(e),
        )
