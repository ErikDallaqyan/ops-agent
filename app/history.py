from app.config import config


def _trim_history(history: list[dict]) -> list[dict]:
    result = list(history)
    for i, msg in enumerate(result):
        copied = {**msg}
        if copied.get("content"):
            text = copied["content"]
            if len(text) > config.agent_context_max_chars:
                copied["content"] = text[:config.agent_context_max_chars] + "\n[truncated]"
        result[i] = copied
    max_entries = config.agent_context_max_exchanges * 3
    if len(result) > max_entries:
        result = result[-max_entries:]
    return result


def _build_messages(history: list[dict] | None, command: str) -> list:
    from langchain_core.messages import HumanMessage, AIMessage, SystemMessage, ToolMessage
    import uuid
    messages = []
    if history:
        for msg in _trim_history(history):
            role = msg.get("role", "")
            content = msg.get("content", "")
            if role == "system":
                messages.append(SystemMessage(content=content))
            elif role == "assistant":
                messages.append(AIMessage(content=content))
            elif role == "user":
                messages.append(HumanMessage(content=content))
            elif role == "tool":
                tid = msg.get("tool_call_id") or str(uuid.uuid4())
                messages.append(ToolMessage(content=content, tool_call_id=tid))
    messages.append(HumanMessage(command))
    return messages
