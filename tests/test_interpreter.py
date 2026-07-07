from app.orchestrator.interpreter import is_tool_call, strip_shell_prompt, strip_tool_call_tags


class TestIsToolCall:
    def test_tool_call_json(self):
        assert is_tool_call('{"name": "run_local"}')

    def test_plain_text_not_tool_call(self):
        assert not is_tool_call("The current date is July 6, 2026.")

    def test_chat_response_not_tool_call(self):
        assert not is_tool_call("Hello! How can I assist you today?")

    def test_tool_call_tag(self):
        assert is_tool_call("<tool_call>run_local</tool_call>")

    def test_tool_call_with_function(self):
        assert is_tool_call("<function=run_local>...</function>")


class TestStripToolCallTags:
    def test_strip_function_tags(self):
        result = strip_tool_call_tags("hello <function=test>...</function> world")
        assert "hello" in result
        assert "world" in result
        assert "<function" not in result

    def test_strip_tool_call_tags(self):
        result = strip_tool_call_tags("a </?tool_call> b")
        assert "a" in result
        assert "b" in result


class TestStripShellPrompt:
    def test_strip_shell_prompt_suffix(self):
        result = strip_shell_prompt("Some text\nuser@host:~$ ")
        assert result == "Some text"

    def test_no_prompt(self):
        result = strip_shell_prompt("Plain text response")
        assert result == "Plain text response"
