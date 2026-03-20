import os

import pytest

from meraki_mcp.config import AppConfig, MerakiMode


@pytest.fixture(autouse=True)
def clear_env():
    original = os.environ.copy()
    for key in list(os.environ):
        if (
            key.startswith("MERAKI")
            or key.startswith("DEMO_")
            or key.startswith("MCP_")
            or key.startswith("OPENAI")
            or key == "PYTHON_DOTENV_DISABLED"
        ):
            os.environ.pop(key, None)
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    yield
    os.environ.clear()
    os.environ.update(original)


def test_local_mode_reads_local_api_key():
    os.environ["MERAKI_MODE"] = "local"
    os.environ["MERAKI_API_KEY"] = "local-key"

    config = AppConfig.from_env()

    assert config.mode is MerakiMode.LOCAL
    assert config.api_key == "local-key"
    assert config.preferred_organization_id is None
    assert config.cache_ttl_seconds == 300
    assert config.sanitization_enabled is False


def test_demo_mode_defaults_to_sanitization_and_aliasing():
    os.environ["MERAKI_MODE"] = "demo"
    os.environ["DEMO_MERAKI_API_KEY"] = "demo-key"

    config = AppConfig.from_env()

    assert config.mode is MerakiMode.DEMO
    assert config.api_key == "demo-key"
    assert config.sanitization_enabled is True
    assert config.alias_entity_names is True


def test_missing_local_key_raises():
    os.environ["MERAKI_MODE"] = "local"

    with pytest.raises(ValueError):
        AppConfig.from_env()


def test_reads_optional_org_id_and_cache_ttl():
    os.environ["MERAKI_MODE"] = "local"
    os.environ["MERAKI_API_KEY"] = "local-key"
    os.environ["MERAKI_ORGANIZATION_ID"] = "org-123"
    os.environ["MERAKI_CACHE_TTL_SECONDS"] = "120"

    config = AppConfig.from_env()

    assert config.preferred_organization_id == "org-123"
    assert config.cache_ttl_seconds == 120
