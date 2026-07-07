from app.config import Config


def test_constructor_overrides():
    c = Config(
        api_base="http://custom:8080/v1",
        api_key="custom-key",
        demo_model="test-model",
        core_model="test-core",
        max_tokens=4096,
    )
    assert c.api_base == "http://custom:8080/v1"
    assert c.api_key == "custom-key"
    assert c.demo_model == "test-model"
    assert c.core_model == "test-core"
    assert c.max_tokens == 4096


def test_ssh_default():
    c = Config()
    assert c.ssh_host == ""
    assert c.ssh_user == ""
    assert c.ssh_port == 22


def test_max_tokens_override():
    c = Config(max_tokens=4096)
    assert c.max_tokens == 4096


def test_timeout_defaults():
    c = Config()
    assert c.api_timeout == 120
    assert c.local_command_timeout == 30
