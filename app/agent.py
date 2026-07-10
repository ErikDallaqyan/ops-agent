import json
import re
import sys
import threading
from pathlib import Path

from langchain_openai import ChatOpenAI

from app.config import config
from app.session import SessionState
from app.history import _build_messages
from app.tools import make_tools
from app.prompts import build_interpreter_system_prompt


def _extract_json_tool_calls(content: str, tool_map: dict) -> list[tuple[str, dict]]:
    decoder = json.JSONDecoder()
    results = []

    fence_re = r'```(?:json)?\s*\n?(.*?)```'
    for m in re.finditer(fence_re, content, re.DOTALL):
        chunk = m.group(1).strip()
        try:
            obj = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("name"), str) and isinstance(obj.get("arguments"), dict):
            if obj["name"] in tool_map:
                results.append((obj["name"], obj["arguments"]))

    if results:
        return results

    pos = 0
    while pos < len(content):
        while pos < len(content) and content[pos] not in '{[':
            pos += 1
        if pos >= len(content):
            break
        try:
            obj, end = decoder.raw_decode(content, pos)
        except json.JSONDecodeError:
            pos += 1
            continue
        if isinstance(obj, dict) and isinstance(obj.get("name"), str) and isinstance(obj.get("arguments"), dict):
            if obj["name"] in tool_map:
                results.append((obj["name"], obj["arguments"]))
        pos = end

    return results


def _contains_tool_call_markers(content: str) -> bool:
    raw = content.strip()
    if not raw:
        return False
    if '```json' in raw:
        return True
    if '<function=' in raw:
        return True
    blocks = re.findall(r'```(?:\w*)\n?(.*?)```', raw, re.DOTALL)
    for block in blocks:
        block = block.strip()
        if block.startswith('{') and '"name"' in block:
            return True
    return False


def _parse_json_tool_call(content: str, tool_map: dict) -> tuple | None:
    raw = content.strip()

    code_fence = "```"
    if raw.startswith(code_fence):
        first_nl = raw.find("\n")
        if first_nl != -1:
            raw = raw[first_nl + 1:]
        close_pos = raw.rfind(code_fence)
        if close_pos != -1:
            raw = raw[:close_pos].strip()
    elif not raw.startswith("{"):
        return None

    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(obj, dict) and isinstance(obj.get("name"), str) and isinstance(obj.get("arguments"), dict):
        if obj["name"] in tool_map:
            return obj["name"], obj["arguments"]
    return None


def _execute_tool(tool_name: str, tool_args: dict, tool_map: dict) -> tuple:
    if tool_name not in tool_map:
        return None, f"Unknown tool: {tool_name}"
    func = tool_map[tool_name].func
    try:
        if tool_args:
            arg = next(iter(tool_args.values()))
            output = func(arg)
        else:
            output = func()
    except Exception as e:
        return None, f"Error: {e}"
    return output, None


_CLEAR_PENDING_WORDS = frozenset({
    "confirm", "cancel", "yes", "no", "y", "n",
    "stop", "nevermind", "abort", "proceed", "continue",
})


def _requires_tool_call(command: str) -> bool:
    cmd = command.strip().lower()
    if not cmd:
        return False
    if any(cmd.startswith(p) for p in (
        "hello", "hi", "hey", "my name is", "i'm ", "i am ", "call me",
        "good morning", "good afternoon", "good evening",
        "what do you do", "what can you do", "what are you", "who are you",
        "what is your purpose", "tell me about yourself",
    )):
        return False
    if cmd in ("hello", "hi", "hey", "yo", "sup", "help", "exit", "quit", "yes", "no", "thanks"):
        return False
    return True


def stream_agent(command: str,
                 history: list[dict] | None = None,
                 session: SessionState | None = None):
    from langchain_core.messages import SystemMessage, AIMessage, ToolMessage
    from app.models import Action, ActionType, OrchestrationResult

    if session is None:
        session = SessionState()
    session.cancel_requested.clear()

    cmd_lower = command.strip().lower()
    if session.pending_command and cmd_lower not in _CLEAR_PENDING_WORDS:
        if not (cmd_lower.startswith("con") or cmd_lower.startswith("can")):
            stale = session.pending_command
            session.pending_command = None
            session.pending_target = "local"
            print(f"[TRACE] stream_agent: auto-cleared stale pending {stale!r}", file=sys.stderr)

    llm = ChatOpenAI(
        model=config.model,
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

    system_prompt = build_interpreter_system_prompt()

    messages = [SystemMessage(content=system_prompt)]
    messages.extend(_build_messages(history, command))

    max_iterations = 10

    last_tool_output = None
    tool_was_called = False
    tool_call_rejected = False

    for _ in range(max_iterations):
        if session.cancel_requested.is_set():
            yield ("error", "Cancelled")
            return

        response = None
        invoke_error = None
        done = threading.Event()

        def _invoke():
            nonlocal response, invoke_error
            try:
                response = llm_with_tools.invoke(messages)
            except Exception as e:
                invoke_error = str(e)
            finally:
                done.set()

        t = threading.Thread(target=_invoke, daemon=True)
        t.start()

        while not done.is_set():
            if session.cancel_requested.wait(timeout=0.5):
                yield ("error", "Cancelled")
                return

        if invoke_error:
            yield ("error", f"LLM call failed: {invoke_error}")
            return

        messages.append(response)

        if hasattr(response, "tool_calls") and response.tool_calls:
            tool_names = [tc["name"] for tc in response.tool_calls]
            print(f"[TRACE] stream_agent: LLM called tools: {tool_names}", file=sys.stderr)
            for tc in response.tool_calls:
                tool_name = tc["name"]
                print(f"[TRACE] stream_agent: executing tool {tool_name}", file=sys.stderr)
                tool_args = tc.get("args", {})
                tool_call_id = tc.get("id", "") if isinstance(tc, dict) else tc.id if hasattr(tc, "id") else ""

                output, err = _execute_tool(tool_name, tool_args, tool_map)
                if err:
                    yield ("error", err)
                    return

                yield ("tool_output", output)
                last_tool_output = output
                tool_was_called = True
                if tool_name in ("confirm", "cancel"):
                    print(f"[TRACE] stream_agent: {tool_name} tool returned: {output!r}", file=sys.stderr)
                messages.append(ToolMessage(content=output, tool_call_id=tool_call_id))

                if output.startswith("BLOCKED"):
                    result = OrchestrationResult(
                        command=command,
                        actions=[Action(type=ActionType.CHAT, target="")],
                        success=True,
                        raw_response=output,
                        tool_outputs=[output],
                    )
                    yield ("done", result)
                    return

            continue

        preview = (response.content or "")[:100].replace("\n", "\\n")
        print(f"[TRACE] stream_agent: LLM returned chat-only: {preview!r}", file=sys.stderr)

        content = (response.content or "").strip()
        if content:

            xml_matches = list(re.finditer(
                r'<function=(\w+)>\s*<parameter=\w+>\s*(.*?)\s*</parameter>\s*</function>',
                content, re.DOTALL,
            ))
            if xml_matches:
                for m in xml_matches:
                    tool_name = m.group(1)
                    tool_arg = m.group(2).strip()

                    output, err = _execute_tool(tool_name, {"__arg1": tool_arg}, tool_map)
                    if err:
                        yield ("error", err)
                        return

                    yield ("tool_output", output)
                    last_tool_output = output
                    tool_was_called = True
                    messages.append(ToolMessage(content=output, tool_call_id="xml"))

                continue

            json_tools = _extract_json_tool_calls(content, tool_map)
            if json_tools:
                for tool_name, tool_args in json_tools:
                    output, err = _execute_tool(tool_name, tool_args, tool_map)
                    if err:
                        yield ("error", err)
                        return

                    yield ("tool_output", output)
                    last_tool_output = output
                    tool_was_called = True
                    messages.append(ToolMessage(content=output, tool_call_id="json"))

                continue

            if _contains_tool_call_markers(content):
                yield ("error", "Model produced an invalid tool-call format. Please rephrase your request.")
                return

            if not tool_was_called and not tool_call_rejected and _requires_tool_call(command):
                tool_call_rejected = True
                correction = (
                    "STOP. You answered without calling a tool.\n\n"
                    "You MUST call the appropriate tool first and use its real "
                    "output. Do not fabricate data. Call the tool NOW."
                )
                messages.append(SystemMessage(content=correction))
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
            output_lines = last_tool_output.splitlines()
            fallback = last_tool_output if len(output_lines) <= 3 else "(done)"
            result = OrchestrationResult(
                command=command,
                actions=[Action(type=ActionType.CHAT, target=fallback)],
                success=True,
                raw_response=last_tool_output,
                tool_outputs=[],
            )
            yield ("token", fallback)
            yield ("done", result)
            return

        yield ("error", "LLM returned empty response")
        return

    yield ("error", "Agent loop exceeded max iterations")
