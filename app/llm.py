import json

from langchain_openai import ChatOpenAI

from app.config import config


_LLM_CACHE: dict[str, ChatOpenAI] = {}


def _client(model: str) -> ChatOpenAI:
    cached = _LLM_CACHE.get(model)
    if cached is not None:
        return cached
    client = ChatOpenAI(
        model=model,
        base_url=config.api_base,
        api_key=config.api_key,
        timeout=config.api_timeout,
        max_retries=2,
        max_tokens=config.max_tokens,
    )
    _LLM_CACHE[model] = client
    return client


def ask(model: str, messages: list[dict]) -> str:
    try:
        result = _client(model).invoke(messages)
        return result.content.strip()
    except Exception as e:
        raise RuntimeError(f"LLM call failed: {e}")


def parse_json_block(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.split("\n")
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
        if raw.startswith("json"):
            raw = raw[4:].strip()
    decoder = json.JSONDecoder()
    for i in range(len(raw)):
        if raw[i] == "{":
            try:
                obj, idx = decoder.raw_decode(raw, i)
                return obj
            except json.JSONDecodeError:
                continue
    raise ValueError("No valid JSON object found in LLM output")
