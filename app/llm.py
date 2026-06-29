import json

import requests

from app.config import config


def ask(model: str, messages: list[dict]) -> str:
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    try:
        resp = requests.post(
            f"{config.api_base}/chat/completions",
            json=payload,
            timeout=config.api_timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"].strip()
    except requests.exceptions.RequestException as e:
        resp_text = getattr(e, "response", None)
        detail = f" (status {resp_text.status_code}: {resp_text.text[:200]})" if resp_text is not None else ""
        raise RuntimeError(f"LLM unreachable at {config.api_base}: {e}{detail}")
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
        raise RuntimeError(f"Unexpected LLM response ({type(e).__name__}): {e}\nRaw: {resp.text[:500]}")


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
    brace = raw.find("{")
    if brace == -1:
        raise ValueError("No JSON object found")
    raw = raw[brace:]
    close = raw.rfind("}")
    if close == -1:
        raise ValueError("No closing brace found")
    raw = raw[:close + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON from LLM: {e}")
