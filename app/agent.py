import time
from typing import Any
from pathlib import Path

from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from app.config import config
from app.session import SessionState
from app.history import _build_messages
from app.tools import make_tools
from app.prompts import build_interpreter_system_prompt


def build_agent(session: SessionState) -> Any:
    llm = ChatOpenAI(
        model=config.demo_model,
        base_url=config.api_base,
        api_key=config.api_key,
        temperature=0.0,
        timeout=config.api_timeout,
        max_retries=2,
        max_tokens=config.max_tokens,
    )
    tools = make_tools(session)
    system_prompt = build_interpreter_system_prompt(str(Path.home()))
    session._agent = create_agent(
        model=llm,
        tools=tools,
        system_prompt=system_prompt,
    )
    return session._agent


def run_agent(command: str,
              history: list[dict] | None = None,
              session: SessionState | None = None) -> dict[str, Any]:
    if session is None:
        session = SessionState()
    agent = build_agent(session)
    messages = _build_messages(history, command)
    for attempt in range(2):
        result = agent.invoke({"messages": messages})
        if attempt == 0 and not result.get("messages", []):
            continue
        return result
    return result


def stream_agent(command: str,
                 history: list[dict] | None = None,
                 session: SessionState | None = None):
    from langchain_core.messages import AIMessageChunk, ToolMessage
    from langchain_core.runnables.config import RunnableConfig
    from app.models import Action, ActionType, OrchestrationResult
    from app.orchestrator.interpreter import strip_tool_call_tags

    if session is None:
        session = SessionState()
    session.cancel_requested.clear()
    agent = build_agent(session)
    messages = _build_messages(history, command)

    chat_tokens = []
    raw_tokens = []
    tool_outputs = []
    error = None

    accumulated_text = ""
    yielded_len = 0
    stream_start = time.monotonic()

    _REPETITION_WINDOW = 8
    _REPETITION_THRESHOLD = 5
    _REPETITION_MIN_SENTENCE_LEN = 20

    try:
        for chunk, _ in agent.stream(
            {"messages": messages},
            config=RunnableConfig(recursion_limit=config.agent_recursion_limit),
            stream_mode="messages",
        ):
            if time.monotonic() - stream_start > config.stream_timeout_seconds:
                yield ("error", "Stopped: response took too long")
                return
            if session.cancel_requested.is_set():
                yield ("error", "Cancelled by user")
                return
            if isinstance(chunk, AIMessageChunk):
                if chunk.content:
                    raw_tokens.append(chunk.content)
                    accumulated_text += chunk.content

                    lower_text = accumulated_text.lower()
                    idx = -1
                    for marker in ("<function", "<tool_call", "<parameter", "</function", "</tool_call", "</parameter"):
                        m_idx = lower_text.find(marker)
                        if m_idx != -1:
                            if idx == -1 or m_idx < idx:
                                idx = m_idx

                    if idx != -1:
                        clean_text = accumulated_text[:idx]
                    else:
                        clean_text = accumulated_text

                    new_text = clean_text[yielded_len:]
                    if new_text:
                        chat_tokens.append(new_text)
                        yield ("token", new_text)
                        yielded_len += len(new_text)

                        if not tool_outputs and len(chat_tokens) >= _REPETITION_WINDOW:
                            text = "".join(chat_tokens)
                            sentences = [
                                s.strip().lower()
                                for s in text.replace("!", ".").replace("?", ".").split(".")
                                if len(s.strip()) > _REPETITION_MIN_SENTENCE_LEN
                            ]
                            if len(sentences) >= _REPETITION_WINDOW:
                                recent = sentences[-_REPETITION_WINDOW:]
                                unique = set(recent)
                                if len(recent) - len(unique) >= _REPETITION_THRESHOLD:
                                    yield ("error", "Stopped: response repeating without making progress")
                                    return
            elif isinstance(chunk, ToolMessage):
                content = chunk.content
                if chunk.name in ("run_local", "run_remote"):
                    content = "[TOOL] " + content
                tool_outputs.append(content)
                yield ("tool_output", content)
    except Exception as e:
        error = f"[{type(e).__name__}] {e}"
        yield ("error", error)
        return

    chat_response = strip_tool_call_tags("".join(chat_tokens)).strip()
    raw_response = "".join(raw_tokens).strip()

    result = OrchestrationResult(
        command=command,
        actions=[Action(type=ActionType.CHAT, target=chat_response)] if chat_response.strip() else [],
        success=error is None,
        error=error,
        raw_response=raw_response,
        tool_outputs=tool_outputs,
    )
    yield ("done", result)
