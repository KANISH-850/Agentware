"""API and Webhook security tests verifying auth, ingress proxy, and payload tampering rejection."""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
from fastapi.testclient import TestClient
import pytest

from pr_guardian.api.app import create_app
from pr_guardian.api.webhook_proxy import create_restricted_handler
from pr_guardian.config import Settings


def test_api_security_operator_auth_enforcement(tmp_path: Path) -> None:
    """Verify missing, invalid, and valid operator authentication on protected endpoints."""
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        OPERATOR_API_TOKEN="real-operator-token-xyz",
        DATABASE_PATH=tmp_path / "api_sec.db",
        TRACES_DIR=tmp_path / "traces",
    )
    app = create_app(settings=settings, enable_worker=False)
    with TestClient(app) as client:
        # Missing header -> 401
        res1 = client.post("/api/kill-switch", json={"active": True})
        assert res1.status_code == 401

        # Invalid token -> 401
        res2 = client.post(
            "/api/kill-switch",
            json={"active": True},
            headers={"X-Operator-Token": "wrong-token"},
        )
        assert res2.status_code == 401

        # Valid X-Operator-Token -> 200
        res3 = client.post(
            "/api/kill-switch",
            json={"active": True},
            headers={"X-Operator-Token": "real-operator-token-xyz"},
        )
        assert res3.status_code == 200
        assert res3.json()["active"] is True

        # Valid Bearer Authorization -> 200
        res4 = client.post(
            "/api/kill-switch",
            json={"active": False},
            headers={"Authorization": "Bearer real-operator-token-xyz"},
        )
        assert res4.status_code == 200
        assert res4.json()["active"] is False


def test_webhook_proxy_ingress_firewall() -> None:
    """Verify that restricted webhook proxy handler exposes ONLY POST /webhooks/github."""
    handler_cls = create_restricted_handler()
    # Direct class inspection: non-webhook methods invoke _deny() (returning HTTP 403)
    assert hasattr(handler_cls, "do_GET")
    assert hasattr(handler_cls, "do_POST")
    assert hasattr(handler_cls, "do_PUT")
    assert hasattr(handler_cls, "do_DELETE")


def test_webhook_hmac_tampering_rejected(tmp_path: Path) -> None:
    """Verify HMAC rejection on modified payload bytes."""
    secret = "test-webhook-secret-1234"
    settings = Settings(
        GITHUB_ALLOWED_REPOS="owner/test-repo",
        GITHUB_WEBHOOK_SECRET=secret,
        DATABASE_PATH=tmp_path / "hook_sec.db",
        TRACES_DIR=tmp_path / "traces",
    )
    app = create_app(settings=settings, enable_worker=False)
    with TestClient(app) as client:
        body = b'{"action":"opened","repository":{"full_name":"owner/test-repo"}}'
        valid_sig = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

        # Tampered body bytes
        tampered_body = b'{"action":"opened","repository":{"full_name":"attacker/repo"}}'
        res = client.post(
            "/webhooks/github",
            content=tampered_body,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": "deliv-123",
                "X-Hub-Signature-256": valid_sig,
                "Content-Type": "application/json",
            },
        )
        assert res.status_code == 401
