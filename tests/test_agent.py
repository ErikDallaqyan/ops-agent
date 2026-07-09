from unittest.mock import MagicMock, patch

import pytest

from app.agent import (
    _parse_json_tool_call,
    _extract_json_tool_calls,
    _contains_tool_call_markers,
    _requires_tool_call,
)
from app.session import SessionState
from app.tools.base import execute_vm, get_vm_ip, _is_shutdown_command
from app.tools.registry import make_tools


# ---------------------------------------------------------------------------
# get_vm_ip
# ---------------------------------------------------------------------------

_VIRSH_OUTPUT_WITH_IP = (
    " Name       MAC address          Protocol     Address\n"
    "-------------------------------------------------------------------------------\n"
    " vnet0      52:54:00:12:34:56    ipv4         192.168.122.45/24\n"
)

_VIRSH_OUTPUT_NO_IP = (
    " Name       MAC address          Protocol     Address\n"
    "-------------------------------------------------------------------------------\n"
)


class TestGetVmIp:
    _SSH_PATCH = patch.multiple(
        "app.config.config",
        ssh_host="linux-host",
        ssh_user="admin",
    )

    def test_parses_virsh_output(self):
        session = SessionState()
        with self._SSH_PATCH, patch("app.tools.base.execute_remote", return_value=_VIRSH_OUTPUT_WITH_IP):
            ip = get_vm_ip(session)
        assert ip == "192.168.122.45"
        assert session.vm_ip == "192.168.122.45"

    def test_caches_ip(self):
        session = SessionState(vm_ip="10.0.0.1")
        with self._SSH_PATCH, patch("app.tools.base.execute_remote") as mock_exec:
            ip = get_vm_ip(session)
        assert ip == "10.0.0.1"
        mock_exec.assert_not_called()

    def test_force_refresh_bypasses_cache(self):
        session = SessionState(vm_ip="10.0.0.1")
        with self._SSH_PATCH, patch("app.tools.base.execute_remote", return_value=_VIRSH_OUTPUT_WITH_IP):
            ip = get_vm_ip(session, force_refresh=True)
        assert ip == "192.168.122.45"

    def test_no_ipv4_row_returns_error(self):
        session = SessionState()
        with self._SSH_PATCH, patch("app.tools.base.execute_remote", return_value=_VIRSH_OUTPUT_NO_IP):
            ip = get_vm_ip(session)
        assert ip.startswith("Error:")
        assert "no ipv4 address" in ip

    def test_ssh_not_configured_returns_error(self):
        session = SessionState()
        with (
            patch("app.config.config.ssh_host", ""),
            patch("app.config.config.ssh_user", ""),
        ):
            ip = get_vm_ip(session)
        assert ip == "Error: SSH not configured"

    def test_propagates_execute_remote_error(self):
        session = SessionState()
        with self._SSH_PATCH, patch("app.tools.base.execute_remote", return_value="Error: SSH command timed out"):
            ip = get_vm_ip(session)
        assert ip.startswith("Error:")

    def test_constructed_command_uses_sudo_system(self):
        session = SessionState()
        with self._SSH_PATCH, patch("app.tools.base.execute_remote", return_value=_VIRSH_OUTPUT_WITH_IP) as mock_exec:
            get_vm_ip(session)
        cmd = mock_exec.call_args[0][0]
        assert "sudo virsh --connect qemu:///system domifaddr itsm-vm" in cmd
        assert "qemu:///session" not in cmd


# ---------------------------------------------------------------------------
# execute_vm
# ---------------------------------------------------------------------------

class TestExecuteVm:
    _SSH_PATCH = patch.multiple(
        "app.config.config",
        ssh_host="linux-host",
        ssh_user="admin",
        vm_ssh_user="vmuser",
        vm_ssh_port=22,
    )

    def test_builds_correct_ssh_command(self):
        session = SessionState(vm_ip="192.168.122.45")
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "Linux vm 6.8.0\n"
        mock_proc.stderr = ""

        with self._SSH_PATCH, patch("app.tools.base.subprocess.run", return_value=mock_proc) as mock_run:
            result = execute_vm("uname -r", session)

        assert result == "Linux vm 6.8.0"
        mock_run.assert_called_once()
        args = mock_run.call_args[0][0]
        assert args[0] == "ssh"
        assert args[1] == "-J"
        assert args[9] == "vmuser@192.168.122.45"
        assert args[10] == "uname -r"

    def test_vm_ssh_not_configured(self):
        session = SessionState()
        with (
            patch("app.config.config.ssh_host", ""),
            patch("app.config.config.ssh_user", ""),
            patch("app.config.config.vm_ssh_user", ""),
        ):
            result = execute_vm("anything", session)
        assert result == "Error: VM SSH not configured"

    def test_retries_on_connection_refused(self):
        session = SessionState(vm_ip="192.168.122.45")

        fail_proc = MagicMock()
        fail_proc.returncode = 255
        fail_proc.stdout = ""
        fail_proc.stderr = "ssh: connect to host 192.168.122.45 port 22: Connection refused"

        success_proc = MagicMock()
        success_proc.returncode = 0
        success_proc.stdout = "it worked\n"
        success_proc.stderr = ""

        virsh_ok = MagicMock()
        virsh_ok.returncode = 0
        virsh_ok.stdout = _VIRSH_OUTPUT_WITH_IP
        virsh_ok.stderr = ""

        # Calls: 1) VM SSH fails, 2) virsh discovery (force_refresh), 3) VM SSH retry succeeds
        mock_procs = [fail_proc, virsh_ok, success_proc]

        with self._SSH_PATCH, patch("app.tools.base.subprocess.run", side_effect=mock_procs):
            result = execute_vm("echo hello", session)

        assert result == "it worked"

    def test_no_retry_on_non_connection_error(self):
        session = SessionState(vm_ip="192.168.122.45")

        fail_proc = MagicMock()
        fail_proc.returncode = 1
        fail_proc.stdout = ""
        fail_proc.stderr = "ls: cannot access /nonexistent: No such file or directory"

        # Only one subprocess.run call: VM SSH fails, no retry since it's not a connection error
        with self._SSH_PATCH, patch("app.tools.base.subprocess.run", return_value=fail_proc):
            result = execute_vm("ls /nonexistent", session)

        assert result == "Error: ls: cannot access /nonexistent: No such file or directory"


# ---------------------------------------------------------------------------
# tool_run_vm
# ---------------------------------------------------------------------------

class TestToolRunVm:
    _SSH_PATCH = patch.multiple(
        "app.config.config",
        ssh_host="linux-host",
        ssh_user="admin",
        vm_ssh_user="vmuser",
    )

    def test_blocks_destructive_commands(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        run_vm = tools["run_vm"]

        with self._SSH_PATCH:
            result = run_vm("rm -rf /")

        assert "BLOCKED on VM" in result
        assert session.pending_command == "rm -rf /"
        assert session.pending_target == "vm"

    def test_passes_safe_commands_to_execute_vm(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        run_vm = tools["run_vm"]

        with self._SSH_PATCH, patch("app.tools.registry.execute_vm", return_value="hello from vm") as mock_exec:
            result = run_vm("echo hello")

        assert result == "hello from vm"
        mock_exec.assert_called_once_with("echo hello", session)

    def test_returns_error_when_vm_ssh_not_configured(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        run_vm = tools["run_vm"]

        with (
            patch("app.config.config.ssh_host", ""),
            patch("app.config.config.ssh_user", ""),
            patch("app.config.config.vm_ssh_user", ""),
        ):
            result = run_vm("echo hello")

        assert result == "Error: VM SSH not configured"

    def test_safe_command_does_not_block(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        run_vm = tools["run_vm"]

        with self._SSH_PATCH, patch("app.tools.registry.execute_vm", return_value="safe output"):
            result = run_vm("ls")

        assert result == "safe output"
        assert session.pending_command is None


# ---------------------------------------------------------------------------
# tool_confirm with VM target
# ---------------------------------------------------------------------------

class TestToolConfirmVm:
    def test_confirm_executes_vm_command(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        confirm = tools["confirm"]

        session.pending_command = "uptime"
        session.pending_target = "vm"

        with patch("app.tools.registry.execute_vm", return_value="up 1 day") as mock_exec:
            result = confirm()

        assert result == "up 1 day"
        mock_exec.assert_called_once_with("uptime", session)
        assert session.pending_command is None
        assert session.pending_target == "local"

    def test_confirm_executes_remote_command(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        confirm = tools["confirm"]

        session.pending_command = "whoami"
        session.pending_target = "remote"

        with patch("app.tools.registry.execute_remote", return_value="root") as mock_exec:
            result = confirm()

        assert result == "root"
        mock_exec.assert_called_once_with("whoami")

    def test_confirm_executes_local_command(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        confirm = tools["confirm"]

        session.pending_command = "whoami"
        session.pending_target = "local"

        with patch("app.tools.registry.execute_local_safe", return_value="erik") as mock_exec:
            result = confirm()

        assert result == "erik"
        mock_exec.assert_called_once_with("whoami")


# ---------------------------------------------------------------------------
# tool_cancel
# ---------------------------------------------------------------------------

class TestToolCancel:
    def test_cancel_clears_pending(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        cancel = tools["cancel"]

        session.pending_command = "rm -rf /"
        session.pending_target = "vm"

        result = cancel()

        assert result == "Cancelled."
        assert session.pending_command is None
        assert session.pending_target == "local"

    def test_cancel_clears_remote_pending(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        cancel = tools["cancel"]

        session.pending_command = "rm -rf /"
        session.pending_target = "remote"

        result = cancel()

        assert result == "Cancelled."
        assert session.pending_command is None
        assert session.pending_target == "local"


# ---------------------------------------------------------------------------
# tool_run_local / tool_run_remote still work after rename
# ---------------------------------------------------------------------------

class TestRunLocalAfterRename:
    def test_run_local_blocks_destructive(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        run_local = tools["run_local"]

        result = run_local("rm -rf /")

        assert "BLOCKED" in result
        assert session.pending_target == "local"

    def test_run_local_passes_safe(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        run_local = tools["run_local"]

        with patch("app.tools.registry.execute_local_safe", return_value="safe"):
            result = run_local("echo hi")

        assert result == "safe"


class TestRunRemoteAfterRename:
    def test_run_remote_blocks_destructive(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        run_remote = tools["run_remote"]

        with patch("app.config.config.ssh_host", "host"), patch("app.config.config.ssh_user", "user"):
            result = run_remote("rm -rf /")

        assert "BLOCKED" in result
        assert session.pending_target == "remote"

    def test_run_remote_passes_safe(self):
        session = SessionState()
        tools = {t.name: t.func for t in make_tools(session)}
        run_remote = tools["run_remote"]

        with (
            patch("app.config.config.ssh_host", "host"),
            patch("app.config.config.ssh_user", "user"),
            patch("app.tools.registry.execute_remote", return_value="remote output"),
        ):
            result = run_remote("echo hi")

        assert result == "remote output"


# ---------------------------------------------------------------------------
# _parse_json_tool_call
# ---------------------------------------------------------------------------

class TestParseJsonToolCall:
    def test_plain_json(self):
        tool_map = {"run_remote": None}
        content = '{"name": "run_remote", "arguments": {"__arg1": "virsh start itsm-vm"}}'
        result = _parse_json_tool_call(content, tool_map)
        assert result is not None
        name, args = result
        assert name == "run_remote"
        assert args["__arg1"] == "virsh start itsm-vm"

    def test_json_in_code_fence(self):
        tool_map = {"run_vm": None}
        content = '```json\n{"name": "run_vm", "arguments": {"__arg1": "free -h"}}\n```'
        result = _parse_json_tool_call(content, tool_map)
        assert result is not None
        name, args = result
        assert name == "run_vm"
        assert args["__arg1"] == "free -h"

    def test_unknown_tool_returns_none(self):
        tool_map = {"run_local": None}
        content = '{"name": "nonexistent", "arguments": {"__arg1": "ls"}}'
        assert _parse_json_tool_call(content, tool_map) is None

    def test_no_json_returns_none(self):
        tool_map = {"run_local": None}
        assert _parse_json_tool_call("Hello world", tool_map) is None

    def test_escaped_chars(self):
        tool_map = {"run_local": None}
        content = '{"name": "run_local", "arguments": {"__arg1": "echo \\"hello world\\""}}'
        result = _parse_json_tool_call(content, tool_map)
        assert result is not None
        name, args = result
        assert args["__arg1"] == 'echo "hello world"'

    def test_multiple_args(self):
        tool_map = {"run_remote": None}
        content = '{"name": "run_remote", "arguments": {"__arg1": "ls", "__arg2": "-la"}}'
        result = _parse_json_tool_call(content, tool_map)
        assert result is not None
        name, args = result
        assert args["__arg1"] == "ls"
        assert args["__arg2"] == "-la"

    def test_json_inside_chat_text_returns_none(self):
        tool_map = {"run_local": None}
        content = (
            'Disk space on this machine:\n'
            '```\n{"name": "run_local", "arguments": {"__arg1": "df -h"}}\n```\n'
            'Filesystem Size Used...\n'
        )
        assert _parse_json_tool_call(content, tool_map) is None

    def test_json_code_fence_with_trailing_text(self):
        tool_map = {"run_local": None}
        content = (
            '```json\n'
            '{"name": "run_local", "arguments": {"__arg1": "df -h"}}\n'
            '```\n'
            'This command will show disk space.\n'
        )
        result = _parse_json_tool_call(content, tool_map)
        assert result is not None
        name, args = result
        assert name == "run_local"
        assert args["__arg1"] == "df -h"


# ---------------------------------------------------------------------------
# _extract_json_tool_calls
# ---------------------------------------------------------------------------

class TestExtractJsonToolCalls:
    tool_map = {"run_local": None, "run_remote": None, "open_app": None, "wait": None, "search_browser": None}

    def test_single_json_fenced(self):
        content = '```json\n{"name": "run_local", "arguments": {"__arg1": "df -h"}}\n```'
        result = _extract_json_tool_calls(content, self.tool_map)
        assert len(result) == 1
        assert result[0] == ("run_local", {"__arg1": "df -h"})

    def test_multiple_json_blocks(self):
        content = (
            '```json\n{"name": "open_app", "arguments": {"__arg1": "chrome"}}\n```\n'
            '```json\n{"name": "wait", "arguments": {"__arg1": "2"}}\n```\n'
            '```json\n{"name": "search_browser", "arguments": {"__arg1": "python"}}\n```'
        )
        result = _extract_json_tool_calls(content, self.tool_map)
        assert len(result) == 3
        assert result[0] == ("open_app", {"__arg1": "chrome"})
        assert result[1] == ("wait", {"__arg1": "2"})
        assert result[2] == ("search_browser", {"__arg1": "python"})

    def test_json_after_chat_text(self):
        content = (
            'Let me check:\n'
            '```json\n{"name": "run_local", "arguments": {"__arg1": "df -h"}}\n```'
        )
        result = _extract_json_tool_calls(content, self.tool_map)
        assert len(result) == 1
        assert result[0] == ("run_local", {"__arg1": "df -h"})

    def test_multiple_bare_json_objects(self):
        content = '{"name": "run_local", "arguments": {"__arg1": "df -h"}}\n{"name": "run_remote", "arguments": {"__arg1": "uname -r"}}'
        result = _extract_json_tool_calls(content, self.tool_map)
        assert len(result) == 2
        assert result[0] == ("run_local", {"__arg1": "df -h"})
        assert result[1] == ("run_remote", {"__arg1": "uname -r"})

    def test_mixed_chat_and_json(self):
        content = (
            'Disk space on this machine:\n'
            '```\n{"name": "run_local", "arguments": {"__arg1": "df -h"}}\n```\n'
            'Filesystem Size Used...\n'
        )
        result = _extract_json_tool_calls(content, self.tool_map)
        assert len(result) == 1
        assert result[0] == ("run_local", {"__arg1": "df -h"})

    def test_no_tool_call_returns_empty(self):
        content = "Hello, how can I help you today?"
        result = _extract_json_tool_calls(content, self.tool_map)
        assert result == []

    def test_unknown_tool_skipped(self):
        content = '{"name": "nonexistent", "arguments": {"__arg1": "ls"}}'
        result = _extract_json_tool_calls(content, self.tool_map)
        assert result == []

    def test_malformed_json_returns_empty(self):
        content = '```json\n{"name": "run_local", "arguments": {"__arg1": "df -h"}\n```'
        result = _extract_json_tool_calls(content, self.tool_map)
        assert result == []


# ---------------------------------------------------------------------------
# _contains_tool_call_markers
# ---------------------------------------------------------------------------

class TestContainsToolCallMarkers:

    def test_json_fence_detected(self):
        assert _contains_tool_call_markers('text ```json {"name":"x"}``` more')

    def test_xml_function_detected(self):
        assert _contains_tool_call_markers('<function=run_local> text')

    def test_non_json_fence_with_json_content_detected(self):
        assert _contains_tool_call_markers('text ```\n{"name": "run_local"}\n``` more')

    def test_plain_chat_not_detected(self):
        assert not _contains_tool_call_markers("Hello, how can I help?")

    def test_empty_not_detected(self):
        assert not _contains_tool_call_markers("")

    def test_df_output_not_detected(self):
        assert not _contains_tool_call_markers("Filesystem      Size  Used Avail Use% Mounted on\n/dev/sda3       104G   25G   73G  26% /")


# ---------------------------------------------------------------------------
# stream_agent regression tests (mocked)
# ---------------------------------------------------------------------------

def _make_fake_response(content: str = "", tool_calls: list | None = None):
    """Build a minimal AIMessage-like object."""

    class FakeToolCall:
        def __init__(self, name, args, id="call_1"):
            self.name = name
            self.args = args
            self.id = id

        def __getitem__(self, key):
            return getattr(self, key)

    class FakeAIMessage:
        def __init__(self, content, tool_calls=None):
            self.content = content
            self._tool_calls = tool_calls or []

        @property
        def tool_calls(self):
            return self._tool_calls

        def __getitem__(self, key):
            return getattr(self, key)

    calls = []
    if tool_calls:
        for tc in tool_calls:
            calls.append(FakeToolCall(tc["name"], tc.get("args", {}), tc.get("id", "call_1")))
    return FakeAIMessage(content, calls)


def _run_stream_agent(command: str, response_sequence: list):
    """Run stream_agent with a sequence of mocked LLM responses."""
    from app.agent import stream_agent
    from app.session import SessionState

    session = SessionState()

    mock_llm_instance = MagicMock()
    # bind_tools must return the same mock so invoke uses our side_effect
    mock_llm_instance.bind_tools.return_value = mock_llm_instance

    responses = list(response_sequence)

    def _invoke_side_effect(*args, **kwargs):
        if responses:
            return responses.pop(0)
        return _make_fake_response(content="finished")

    mock_llm_instance.invoke.side_effect = _invoke_side_effect

    mock_llm_cls = MagicMock(return_value=mock_llm_instance)

    events = []
    with patch("app.agent.ChatOpenAI", mock_llm_cls):
        for event_type, data in stream_agent(command, session=session):
            events.append((event_type, data))
            if event_type in ("done", "error"):
                break

    return events, session


class TestStreamAgentJsonToolCalls:

    def test_single_valid_json_call(self):
        content = '```json\n{"name": "run_local", "arguments": {"__arg1": "echo hello"}}\n```'
        resp = _make_fake_response(content=content)
        events, _ = _run_stream_agent("say hello", [resp])
        assert any(et == "tool_output" for et, _ in events), f"Expected tool_output, got events: {events}"
        tool_outputs = [d for et, d in events if et == "tool_output"]
        assert len(tool_outputs) == 1
        assert "hello" in tool_outputs[0] or tool_outputs[0] == "(no output)"

    def test_multiple_json_calls(self):
        content = (
            '```json\n{"name": "run_local", "arguments": {"__arg1": "echo first"}}\n```\n'
            '```json\n{"name": "run_local", "arguments": {"__arg1": "echo second"}}\n```'
        )
        resp = _make_fake_response(content=content)
        events, _ = _run_stream_agent("test multi", [resp])
        tool_outputs = [d for et, d in events if et == "tool_output"]
        assert len(tool_outputs) == 2, f"Expected 2 tool_outputs, got {len(tool_outputs)}: {tool_outputs}"

    def test_malformed_tool_call_shows_error_not_chat(self):
        content = (
            '```json\n{"name": "run_local", "arguments": {"__arg1": "df -h"}}\n```\n'
            '```json\n{"name": "run_remote", "arguments": {"__arg1": "uname -r"}}\n```'
        )
        resp = _make_fake_response(content=content)
        events, _ = _run_stream_agent("test", [resp])
        # With the new multi-extract, this is actually valid and should produce 2 tool_outputs
        # But let's test a truly malformed case instead:
        pass

    def test_truly_malformed_does_not_show_as_chat(self):
        content = '```json\n{"name": "run_local", "arguments": {"__arg1": "df -h"}\n```'
        resp = _make_fake_response(content=content)
        events, _ = _run_stream_agent("test", [resp])
        token_texts = [d for et, d in events if et == "token"]
        errors = [d for et, d in events if et == "error"]
        assert not token_texts, f"Malformed tool call should not yield token, got: {token_texts}"
        assert any("invalid tool-call" in d.lower() for d in errors), f"Expected invalid tool-call error, got errors: {errors}"

    def test_single_xml_call(self):
        content = '<function=run_local> <parameter=__arg1> echo hello </parameter> </function>'
        resp = _make_fake_response(content=content)
        events, _ = _run_stream_agent("say hello", [resp])
        assert any(et == "tool_output" for et, _ in events), f"Expected tool_output, got events: {events}"

    def test_multiple_xml_calls(self):
        content = (
            '<function=run_local> <parameter=__arg1> echo first </parameter> </function>\n'
            '<function=run_local> <parameter=__arg1> echo second </parameter> </function>'
        )
        resp = _make_fake_response(content=content)
        events, _ = _run_stream_agent("test multi xml", [resp])
        tool_outputs = [d for et, d in events if et == "tool_output"]
        assert len(tool_outputs) == 2, f"Expected 2 tool_outputs, got {len(tool_outputs)}: {tool_outputs}"


# ---------------------------------------------------------------------------
# _requires_tool_call
# ---------------------------------------------------------------------------

class TestRequiresToolCall:
    def test_system_query_returns_true(self):
        assert _requires_tool_call("how much free disk space")

    def test_remote_query_returns_true(self):
        assert _requires_tool_call("check disk space on the remote pc")

    def test_vm_query_returns_true(self):
        assert _requires_tool_call("how much memory in the vm")

    def test_process_query_returns_true(self):
        assert _requires_tool_call("which 3 processes use most cpu")

    def test_greeting_returns_false(self):
        assert not _requires_tool_call("hello")

    def test_name_intro_returns_false(self):
        assert not _requires_tool_call("my name is bob")

    def test_hi_returns_false(self):
        assert not _requires_tool_call("hi")

    def test_empty_returns_false(self):
        assert not _requires_tool_call("")


# ---------------------------------------------------------------------------
# stream_agent — tool-less response re-prompt behavior
# ---------------------------------------------------------------------------

class TestStreamAgentReprompt:
    def test_tool_less_response_rejected_and_retried(self):
        resp1 = _make_fake_response(content="The remote PC has 73Gi free.")
        resp2 = _make_fake_response(content='```json\n{"name": "run_local", "arguments": {"__arg1": "echo ok"}}\n```')
        events, _ = _run_stream_agent("check disk space on remote", [resp1, resp2])
        assert any(et == "tool_output" for et, _ in events), (
            f"After re-prompt the model should call a tool. Events: {events}"
        )

    def test_greeting_not_rejected(self):
        resp = _make_fake_response(content="Hello! How can I help you?")
        events, _ = _run_stream_agent("hello", [resp])
        token_texts = [d for et, d in events if et == "token"]
        assert any("Hello" in t for t in token_texts), f"Greeting should pass through. Events: {events}"
        errors = [d for et, d in events if et == "error"]
        assert not errors, f"Greeting should not produce error. Errors: {errors}"


class TestIsShutdownCommand:
    def test_shutdown_sudo(self):
        assert _is_shutdown_command("sudo shutdown -h now")

    def test_reboot_sudo(self):
        assert _is_shutdown_command("sudo reboot")

    def test_poweroff_sudo(self):
        assert _is_shutdown_command("sudo poweroff")

    def test_systemctl_poweroff_sudo(self):
        assert _is_shutdown_command("sudo systemctl poweroff")

    def test_systemctl_reboot_sudo(self):
        assert _is_shutdown_command("sudo systemctl reboot")

    def test_halt_sudo(self):
        assert _is_shutdown_command("sudo halt")

    def test_not_shutdown(self):
        assert not _is_shutdown_command("ls -la")

    def test_not_shutdown_sudo(self):
        assert not _is_shutdown_command("sudo apt update")

    def test_virsh_not_shutdown(self):
        assert not _is_shutdown_command("sudo virsh start itsm-vm")

    def test_empty_string(self):
        assert not _is_shutdown_command("")

    def test_plain_shutdown(self):
        assert _is_shutdown_command("shutdown")

    def test_plain_poweroff(self):
        assert _is_shutdown_command("poweroff")



