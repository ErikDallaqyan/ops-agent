import re
import shlex
import sys
from pathlib import Path


_INTERPRETER_COMMANDS = frozenset({
    "bash", "sh", "zsh", "ksh", "dash",
    "python3", "python",
    "perl", "ruby", "osascript", "lua", "node",
})

_DESTRUCTIVE_COMMANDS = frozenset({
    "rm", "mv", "cp", "mkdir", "rmdir", "chmod", "chown", "ln", "dd",
    "truncate", "fdisk", "mkfs", "format",
    "shutdown", "reboot", "halt", "poweroff",
    "sudo", "doas", "kill", "pkill", "killall",
    "launchctl", "systemctl", "service",
    "docker", "podman",
    "ssh", "scp", "rsync",
    "crontab", "mount", "umount",
    "passwd", "useradd", "userdel", "usermod",
})

_SHELL_META_TOKENS = frozenset({
    "|", ";", "&&", "||", ">", ">>", "<", "&>", ">&", ">|", "2>", "2>&1",
})

_COMMON_COMMANDS = _DESTRUCTIVE_COMMANDS | _INTERPRETER_COMMANDS | frozenset({
    "ls", "df", "du", "ps", "cat", "head", "tail",
    "grep", "egrep", "fgrep", "rg", "awk", "sed", "sort", "uniq", "wc",
    "cut", "tr", "tee", "xargs", "comm", "diff", "cmp",
    "uname", "whoami", "pwd", "echo", "printf",
    "which", "type", "env", "printenv", "date",
    "uptime", "w", "who", "id", "hostname", "dmesg", "file",
    "dig", "nslookup", "host",
    "ifconfig", "ip", "netstat", "ss",
    "sysctl", "diskutil", "defaults",
    "system_profiler", "sw_vers", "arch", "machine",
    "top", "htop", "iostat", "vm_stat",
    "find", "ping", "curl", "wget",
    "zip", "unzip", "tar", "gzip", "gunzip", "bzip2", "xz",
    "git", "make",
    "apt", "apt-get", "dnf", "yum", "brew", "port", "pip", "pip3",
    "screen", "tmux", "nohup",
})

_DOCKER_DESTRUCTIVE_SUBCOMMANDS = frozenset({
    "run", "rm", "rmi", "kill", "stop", "start", "restart",
    "pause", "unpause", "create", "exec", "commit", "push",
    "build", "save", "load", "import", "export", "tag",
})

_SYSTEMCTL_DESTRUCTIVE_SUBCOMMANDS = frozenset({
    "start", "stop", "restart", "reload", "enable", "disable",
    "mask", "unmask", "daemon-reload", "kill",
})

_BREW_DESTRUCTIVE_SUBCOMMANDS = frozenset({
    "install", "uninstall", "reinstall", "update", "upgrade",
    "pin", "unpin", "link", "unlink", "switch",
})

_PIP_DESTRUCTIVE_SUBCOMMANDS = frozenset({
    "install", "uninstall", "download",
})

_CONVERSATIONAL_PREFIXES = (
    "i can", "i'm", "i am", "hello", "hi", "sure,", "of course",
    "here's", "here is", "you can", "let me", "i'll",
)


def _command_is_destructive(command: str) -> bool:
    try:
        parts = shlex.split(command)
    except ValueError:
        return True
    if not parts:
        return False

    while parts and re.match(r'^\w+=', parts[0]):
        parts.pop(0)
    if parts and parts[0] == "env":
        parts.pop(0)
        while parts and re.match(r'^\w+=', parts[0]):
            parts.pop(0)
    if not parts:
        return False
    base = Path(parts[0]).name

    if base in _INTERPRETER_COMMANDS:
        return "-c" in parts or "-e" in parts
    if base == "find":
        for flag in ("-delete", "-exec", "-execdir", "-ok"):
            if flag in parts:
                return True
        return False
    if base in ("curl", "wget"):
        dangerous = ("-o", "--output", "-O", "--remote-name") if base == "curl" \
                    else ("-O", "--output-document")
        if any(f in parts for f in dangerous):
            return True
        return False
    if base == "docker":
        if len(parts) > 1 and parts[1] not in _DOCKER_DESTRUCTIVE_SUBCOMMANDS:
            return False
        return True
    if base == "systemctl":
        if len(parts) > 1 and parts[1] not in _SYSTEMCTL_DESTRUCTIVE_SUBCOMMANDS:
            return False
        return True
    if base == "brew":
        if len(parts) > 1 and parts[1] not in _BREW_DESTRUCTIVE_SUBCOMMANDS:
            return False
        return True
    if base == "pip" or base == "pip3":
        if len(parts) > 1 and parts[1] not in _PIP_DESTRUCTIVE_SUBCOMMANDS:
            return False
        return True

    return base in _DESTRUCTIVE_COMMANDS


def _split_pipeline(command: str) -> list[str]:
    segments: list[str] = []
    buf: list[str] = []
    in_sq = False
    in_dq = False
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        if ch == "|" and not in_sq and not in_dq:
            if i + 1 < len(command) and command[i + 1] == "|":
                buf.append(ch)
                buf.append(command[i + 1])
                i += 1
            else:
                segments.append("".join(buf).strip())
                buf = []
                if i + 1 < len(command) and command[i + 1] == "&":
                    i += 1
        else:
            buf.append(ch)
        i += 1
    segments.append("".join(buf).strip())
    return [s for s in segments if s]


def _has_chaining_outside_quotes(text: str) -> bool:
    in_sq = False
    in_dq = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        if not in_sq and not in_dq:
            if ch == ";":
                return True
            if ch == "&" and i + 1 < len(text) and text[i + 1] == "&":
                return True
            if ch == "|" and i + 1 < len(text) and text[i + 1] == "|":
                return True
        i += 1
    return False


def _needs_confirmation(command: str) -> bool:
    if "`" in command or "$(" in command:
        _trace_needs_confirmation(command, True, "backtick/subshell")
        return True

    if _has_chaining_outside_quotes(command):
        _trace_needs_confirmation(command, True, "chaining")
        return True

    try:
        parts = shlex.split(command)
    except ValueError:
        _trace_needs_confirmation(command, True, "shlex-split-fail")
        return True
    if not parts:
        _trace_needs_confirmation(command, False, "empty")
        return False

    for token in parts[1:]:
        if token in _SHELL_META_TOKENS and token != "|":
            _trace_needs_confirmation(command, True, "meta-token")
            return True
        if re.match(r"^\d*[<>]", token):
            _trace_needs_confirmation(command, True, "redirection")
            return True

    if "|" in command:
        segments = _split_pipeline(command)
        for segment in segments:
            if _command_is_destructive(segment):
                _trace_needs_confirmation(command, True, f"pipeline-destructive-segment")
                return True
            try:
                seg_parts = shlex.split(segment)
            except ValueError:
                _trace_needs_confirmation(command, True, "pipeline-shlex-fail")
                return True
            if seg_parts and Path(seg_parts[0]).name in _INTERPRETER_COMMANDS:
                _trace_needs_confirmation(command, True, f"pipeline-interpreter:{seg_parts[0]}")
                return True
            if re.search(r"(?<!\w)\d*[<>]", segment):
                _trace_needs_confirmation(command, True, "pipeline-redirection")
                return True
        _trace_needs_confirmation(command, False, "pipeline-safe")
        return False

    result = _command_is_destructive(command)
    _trace_needs_confirmation(command, result, "destructive-check")
    return result


def _trace_needs_confirmation(command: str, result: bool, reason: str) -> None:
    print(f"[TRACE] _needs_confirmation({command!r}) -> {result} ({reason})", file=sys.stderr)


def _looks_like_shell_command(text: str) -> bool:
    try:
        parts = shlex.split(text)
    except ValueError:
        return False
    if not parts:
        return False
    return Path(parts[0]).name in _COMMON_COMMANDS
