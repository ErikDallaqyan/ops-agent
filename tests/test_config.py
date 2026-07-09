from app.config import Config


def test_constructor_overrides():
    c = Config(
        api_base="http://custom:8080/v1",
        api_key="custom-key",
        model="test-model",
        max_tokens=4096,
    )
    assert c.api_base == "http://custom:8080/v1"
    assert c.api_key == "custom-key"
    assert c.model == "test-model"
    assert c.max_tokens == 4096


def test_ssh_default():
    # The defaults for ssh_host/ssh_user come from os.environ at class
    # definition time.  If a developer has ITSM_SSH_HOST in their .env/file
    # the default will be non-empty.  Here we only assert fields that are
    # always hardcoded.
    c = Config()
    assert c.ssh_port == 22
    assert c.ssh_timeout == 15


def test_max_tokens_override():
    c = Config(max_tokens=4096)
    assert c.max_tokens == 4096


def test_timeout_defaults():
    c = Config()
    assert c.api_timeout == 120
    assert c.local_command_timeout == 30
