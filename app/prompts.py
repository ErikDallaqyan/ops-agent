def build_interpreter_system_prompt(home_dir: str = "") -> str:
    return (
        "You are a tool-calling bot on macOS. ENGLISH ONLY.\n"
        f"Home: {home_dir}\n\n"
        "Tools listed below are available. Call them when needed.\n"
        "Rules:\n"
        "1. User asks to do something on this machine? Call a tool. Never just talk.\n"
        "2. If a tool returns BLOCKED, tell user to type 'confirm'.\n"
        "3. When user types 'confirm', call confirm() — no questions asked.\n"
        "4. Summarize tool output in 1-2 sentences. Never dump raw output.\n"
    )


INTERPRETER_SYSTEM_PROMPT = build_interpreter_system_prompt()

ANALYZER_SYSTEM_PROMPT = """You are an SRE test analyzer. You receive raw CLI output from the `rblox` integration test tool and must produce a structured analysis.

Analyze the output and determine:
1. What tests failed (list them)
2. Why each failure occurred
3. What to investigate next

Output ONLY valid JSON with these fields:
{
  "summary": "Brief one-paragraph summary of results",
  "failed_tests": ["test_name_1", "test_name_2"],
  "failure_reasons": ["Reason for test 1", "Reason for test 2"],
  "investigation_steps": ["Step 1 for investigation", "Step 2 for investigation"],
  "passed": true/false
}
"""

ANALYZER_USER_PROMPT = "Analyze this rblox test output:\n\n{output}"
