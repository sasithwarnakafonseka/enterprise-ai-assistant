import pytest

from app.core.config import ProductionConfigError, Settings, validate_production

STRONG = dict(environment="production", llm_provider="anthropic", redis_url="redis://:pw@redis:6379/0",
              jwt_secret="x" * 48, mcp_transport="http", mcp_service_token="t" * 32, langsmith_tracing=False,
              demo_viewer_password="v" * 16, demo_analyst_password="a" * 16, demo_admin_password="d" * 16)


def test_production_accepts_hardened_config():
    s = validate_production(Settings(_env_file=None, **STRONG))
    assert s.checkpointer == "sqlite" and s.is_production


@pytest.mark.parametrize("override,needle", [
    ({"llm_provider": "fake"}, "LLM_PROVIDER=fake"),
    ({"redis_url": ""}, "REDIS_URL"),
    ({"jwt_secret": "short"}, "JWT_SECRET"),
    ({"demo_admin_password": "admin123"}, "DEMO_ADMIN_PASSWORD"),
    ({"mcp_service_token": "abc"}, "MCP_SERVICE_TOKEN"),
    ({"log_level": "DEBUG"}, "DEBUG"),
])
def test_production_rejects_dev_shortcuts_without_leaking_values(override, needle):
    with pytest.raises(ProductionConfigError) as exc:
        validate_production(Settings(_env_file=None, **{**STRONG, **override}))
    msg = str(exc.value)
    assert needle in msg and "redis://:pw" not in msg and "x" * 48 not in msg   # names problems, never secrets


def test_development_is_permissive():
    s = validate_production(Settings(_env_file=None, environment="development", llm_provider="fake"))
    assert len(s.jwt_secret) >= 32 and s.checkpointer == "memory"
