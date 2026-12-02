import json
import logging

import pytest
from typer.testing import CliRunner

from mcp_sharepoint import __version__
from mcp_sharepoint.cli import app
from mcp_sharepoint.logging_config import JsonFormatter, setup_logging

pytestmark = pytest.mark.unit
runner = CliRunner()


def test_version():
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0 and result.stdout.strip() == __version__


def test_check_config_ok(monkeypatch):
    monkeypatch.setenv("MCPSP_ALLOWED_EMAIL_DOMAINS", "anikatechsolution.co.uk")
    result = runner.invoke(app, ["check-config"])
    assert result.exit_code == 0
    assert "Configuration OK" in result.stdout
    assert '"anikatechsolution.co.uk"' in result.stdout


def test_check_config_rejects_unsafe_production(monkeypatch):
    monkeypatch.setenv("MCPSP_ENVIRONMENT", "production")
    result = runner.invoke(app, ["check-config"])
    assert result.exit_code == 2
    assert "production requires MCPSP_BACKEND=graph" in result.output


def test_stdio_refused_in_production(monkeypatch):
    for k, v in {
        "MCPSP_ENVIRONMENT": "production",
        "MCPSP_BACKEND": "graph",
        "MCPSP_TENANT_ID": "t",
        "MCPSP_GRAPH_CLIENT_ID": "c",
        "MCPSP_GRAPH_CLIENT_SECRET": "s",
        "MCPSP_AUTH_MODE": "entra",
        "MCPSP_AUTH_AUDIENCE": "api://c",
        "MCPSP_ALLOWED_EMAIL_DOMAINS": "x.com",
    }.items():
        monkeypatch.setenv(k, v)
    result = runner.invoke(app, ["stdio"])
    assert result.exit_code == 2


def test_json_formatter_emits_cloud_logging_fields():
    record = logging.LogRecord(
        "mcp_sharepoint.audit", logging.INFO, __file__, 1, "tool_call %s", ("x",), None
    )
    record.event = "tool_call"
    record.caller = {"name": "a@b.com"}
    out = json.loads(JsonFormatter().format(record))
    assert out["severity"] == "INFO"
    assert out["message"] == "tool_call x"
    assert out["event"] == "tool_call"
    assert out["caller"] == {"name": "a@b.com"}


def test_json_formatter_includes_exception():
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    assert "ValueError: boom" in json.loads(JsonFormatter().format(record))["exception"]


def test_setup_logging_installs_single_handler():
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        setup_logging("DEBUG", json_logs=True)
        assert len(root.handlers) == 1
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
        assert logging.getLogger("httpx").level == logging.WARNING
    finally:
        root.handlers[:], level = saved
        root.setLevel(level)
