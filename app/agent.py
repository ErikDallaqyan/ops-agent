import json
import re
from typing import Any
from pathlib import Path

from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from app.config import config
from app.session import SessionState
from app.history import _build_messages
from app.tools import make_tools
from app.prompts import build_interpreter_system_prompt


_JSON_TOOL_RE = re.compile(
    r'(?:```(?:json)?\s*)?\{\s*"name"\s*:\s*"(.*?)"\s*,\s*"arguments"\s*:\s*\{(.*?)\}\s*\}(?:\s*```)?',
    re.DOTALL,
)


def _parse_json_tool_call(content: str, tool_map: dict) -> tuple | None:
    m = _JSON_TOOL_RE.search(content)
    if not m:
        return None
    tool_name = m.group(1)
    if tool_name not in tool_map:
        return None
    args_raw = m.group(2).strip()
    tool_args: dict = {}
    for kv in re.finditer(r'"(.*?)"\s*:\s*"(.*?)"(?:,|$)', args_raw):
        key, val = kv.group(1), kv.group(2)
        val = val.replace('\\"', '"').replace("\\n", "\n")
        tool_args[key] = val
    return tool_name, tool_args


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
    from langchain_core.messages import SystemMessage, AIMessage, ToolMessage
    from app.models import Action, ActionType, OrchestrationResult

    if session is None:
        session = SessionState()
    session.cancel_requested.clear()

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
    tool_map = {t.name: t for t in tools}
    llm_with_tools = llm.bind_tools(tools)

    home_dir = str(Path.home())
    system_prompt = build_interpreter_system_prompt(home_dir)

    messages = [SystemMessage(content=system_prompt)]
    messages.extend(_build_messages(history, command))

    max_iterations = 10

    last_tool_output = None

    for _ in range(max_iterations):
        if session.cancel_requested.is_set():
            yield ("error", "Cancelled")
            return

        try:
            response = llm_with_tools.invoke(messages)
        except Exception as e:
            yield ("error", f"LLM call failed: {e}")
            return

        messages.append(response)

        if hasattr(response, "tool_calls") and response.tool_calls:
            for tc in response.tool_calls:
                tool_name = tc["name"]
                tool_args = tc.get("args", {})

                if tool_name not in tool_map:
                    yield ("error", f"Unknown tool: {tool_name}")
                    return

                tool_func = tool_map[tool_name].func

                try:
                    if tool_args:
                        arg = next(iter(tool_args.values()))
                        output = tool_func(arg)
                    else:
                        output = tool_func()
                except Exception as e:
                    output = f"Error: {e}"

                yield ("tool_output", output)
                last_tool_output = output

                tool_call_id = tc.get("id", "") if isinstance(tc, dict) else tc.id if hasattr(tc, "id") else ""
                messages.append(ToolMessage(content=output, tool_call_id=tool_call_id))

            continue

        content = (response.content or "").strip()
        if content:

            m = re.search(
                r'<function=(\w+)>\s*<parameter=\w+>\s*(.*?)\s*</parameter>\s*</function>',
                content, re.DOTALL,
            )
            if m:
                tool_name = m.group(1)
                tool_arg = m.group(2).strip()

                if tool_name not in tool_map:
                    yield ("error", f"Unknown tool: {tool_name}")
                    return

                tool_func = tool_map[tool_name].func
                try:
                    output = tool_func(tool_arg)
                except Exception as e:
                    output = f"Error: {e}"

                yield ("tool_output", output)
                last_tool_output = output
                messages.append(ToolMessage(content=output, tool_call_id="xml"))
                continue

            json_tool = _parse_json_tool_call(content, tool_map)
            if json_tool:
                tool_name, tool_args = json_tool
                tool_func = tool_map[tool_name].func
                try:
                    if tool_args:
                        arg = next(iter(tool_args.values()))
                        output = tool_func(arg)
                    else:
                        output = tool_func()
                except Exception as e:
                    output = f"Error: {e}"

                yield ("tool_output", output)
                last_tool_output = output
                messages.append(ToolMessage(content=output, tool_call_id="json"))
                continue

            result = OrchestrationResult(
                command=command,
                actions=[Action(type=ActionType.CHAT, target=content)],
                success=True,
                raw_response=content,
                tool_outputs=[],
            )
            yield ("token", content)
            yield ("done", result)
            return

        if last_tool_output:
            result = OrchestrationResult(
                command=command,
                actions=[Action(type=ActionType.CHAT, target=last_tool_output)],
                success=True,
                raw_response=last_tool_output,
                tool_outputs=[],
            )
            yield ("token", last_tool_output)
            yield ("done", result)
            return

        yield ("error", "LLM returned empty response")
        return

    yield ("error", "Agent loop exceeded max iterations")
