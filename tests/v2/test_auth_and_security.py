"""
tests/v2/test_auth_and_security.py — V2.2 Security & Authentication Tests
========================================================================
Validates Phase 1 Security Hardening:
  - Health endpoint does NOT expose local token
  - Unauthenticated requests to /api/ endpoints receive 401 Unauthorized
  - Requests with Bearer <LOCAL_AUTH_TOKEN> succeed (or proceed past auth gate)
  - Approval hash collision test: two different code payloads generate distinct hashes
  - Session-bound approval callback targets only originating session
"""

import sys
import json
import hashlib
from pathlib import Path
from unittest.mock import MagicMock, AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from server.api_server import app, LOCAL_AUTH_TOKEN
from modules.security.permission_engine import PermissionEngine, ActionCategory, RiskLevel


@pytest.fixture
def client():
    return TestClient(app)


class TestApiAuthentication:
    def test_health_endpoint_unauthenticated_and_no_token_leak(self, client):
        res = client.get("/api/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "ok"
        assert data["auth_required"] is True
        # Critical security check: token must NOT be returned in health response
        assert "token" not in data

    def test_protected_endpoints_require_auth(self, client):
        protected_routes = [
            ("GET", "/api/tasks"),
            ("GET", "/api/models"),
            ("GET", "/api/settings"),
            ("POST", "/api/message"),
            ("GET", "/api/memory/facts"),
        ]
        for method, route in protected_routes:
            if method == "GET":
                res = client.get(route)
            else:
                res = client.post(route, json={})
            assert res.status_code == 401, f"{route} should return 401 when unauthenticated"
            assert "Unauthorized" in res.json().get("detail", "")

    def test_protected_endpoint_with_valid_bearer_token(self, client):
        headers = {"Authorization": f"Bearer {LOCAL_AUTH_TOKEN}"}
        res = client.get("/api/settings", headers=headers)
        # Should pass auth gate and return 200
        assert res.status_code == 200


class TestApprovalCacheCollision:
    @pytest.mark.asyncio
    async def test_different_code_payloads_generate_distinct_keys(self):
        call_count = [0]
        async def mock_callback(action, details, **kw):
            call_count[0] += 1
            return True

        pe = PermissionEngine(approval_callback=mock_callback)

        # First script
        code1 = "print('Script 1')"
        auth1, _ = await pe.verify_and_authorize("execute_code", {"code": code1})
        assert auth1 is True
        assert call_count[0] == 1

        # Second script: must NOT match approval cache of script 1
        code2 = "import os; os.system('whoami')"
        auth2, _ = await pe.verify_and_authorize("execute_code", {"code": code2})
        assert auth2 is True
        assert call_count[0] == 2, "Second different code payload must trigger its own approval!"

    @pytest.mark.asyncio
    async def test_identical_payload_reuses_cache(self):
        call_count = [0]
        async def mock_callback(action, details, **kw):
            call_count[0] += 1
            return True

        pe = PermissionEngine(approval_callback=mock_callback)
        pe.policies["custom_sensitive_action"] = (RiskLevel.HIGH, True)

        # Use an action category that requires approval but permits caching (not in ALWAYS_REQUIRE_FRESH_APPROVAL)
        auth1, _ = await pe.verify_and_authorize("custom_sensitive_action", {"key": "val1"})
        assert auth1 is True
        assert call_count[0] == 1

        # Re-running exact same payload should hit session cache
        auth2, reason = await pe.verify_and_authorize("custom_sensitive_action", {"key": "val1"})
        assert auth2 is True
        assert call_count[0] == 1, "Identical non-sensitive payload should reuse session cache"
        assert "active session permission" in reason


class TestApiKeyScopeEnforcement:
    def test_scoped_api_key_permits_allowed_endpoint(self, client):
        mock_rt = MagicMock()
        mock_rt.key_mgr.validate_key.return_value = {
            "key_id": "k1",
            "name": "chat-only",
            "permissions": ["chat"]
        }
        mock_rt.session_db.create_session.return_value = None
        mock_rt.session_db.add_message.return_value = None
        mock_rt.intent.classify.return_value = {"intent": "chat"}
        mock_rt.llm.generate.return_value = "Hello"

        with patch("server.api_server.get_runtime", return_value=mock_rt):
            app.state.jarvis = mock_rt
            headers = {"Authorization": "Bearer jarvis_test_chat_key"}
            # POST /api/command requires 'chat' scope
            res = client.post("/api/command", json={"command": "hi", "session_id": "s1"}, headers=headers)
            assert res.status_code == 200

    def test_scoped_api_key_blocks_unauthorized_scope(self, client):
        mock_rt = MagicMock()
        mock_rt.key_mgr.validate_key.return_value = {
            "key_id": "k2",
            "name": "chat-only",
            "permissions": ["chat"]
        }

        with patch("server.api_server.get_runtime", return_value=mock_rt):
            app.state.jarvis = mock_rt
            headers = {"Authorization": "Bearer jarvis_test_chat_key"}
            # POST /api/image/generate requires 'media' scope, which this key lacks
            res = client.post("/api/image/generate", json={"prompt": "cyberpunk city"}, headers=headers)
            assert res.status_code == 403
            assert "lacks required scope 'media'" in res.json().get("detail", "")

    def test_chat_only_key_blocked_on_all_media_and_admin_key_routes(self, client):
        mock_rt = MagicMock()
        mock_rt.key_mgr.validate_key.return_value = {
            "key_id": "k_chat",
            "name": "chat-only",
            "permissions": ["chat"],
        }
        with patch("server.api_server.get_runtime", return_value=mock_rt):
            app.state.jarvis = mock_rt
            headers = {"Authorization": "Bearer jv_live_chat_only"}

            # RB-06: media routes rejected with 403
            for method, path, body in [
                ("GET", "/api/image/models", None),
                ("GET", "/api/media/asset/1", None),
                ("GET", "/api/image/sessions", None),
                ("POST", "/api/image/segment", {"image": "abc"}),
                ("POST", "/api/image/remove-bg", {"image": "abc"}),
                ("POST", "/api/image/replace-bg", {"image": "abc"}),
                ("POST", "/api/image/outpaint", {"image": "abc"}),
                ("GET", "/api/image/library", None),
                ("DELETE", "/api/image/library/1", None),
            ]:
                r = client.request(method, path, json=body, headers=headers)
                assert r.status_code == 403, f"{method} {path} expected 403, got {r.status_code}"

            # RB-07: key management routes rejected with 403 for non-admin
            for method, path, body in [
                ("GET", "/api/keys", None),
                ("POST", "/api/keys/create", {"name": "x", "permissions": ["chat"]}),
                ("DELETE", "/api/keys/k1", None),
                ("POST", "/api/keys/k1/rotate", None),
            ]:
                r = client.request(method, path, json=body, headers=headers)
                assert r.status_code == 403, f"{method} {path} expected 403, got {r.status_code}"


class TestRevocationStorageWebSocketAndSSRF:
    def test_revoked_api_key_immediately_rejected(self, client, tmp_path):
        from server.api_keys import APIKeyManager
        with patch("server.api_keys.DB_PATH", tmp_path / "keys.sqlite"):
            mgr = APIKeyManager()
            created = mgr.create_key("temp", ["chat", "media"])
            raw_key = created["key"]
            key_id = created["key_id"]

            mock_rt = MagicMock()
            mock_rt.key_mgr = mgr
            with patch("server.api_server.get_runtime", return_value=mock_rt):
                app.state.jarvis = mock_rt
                headers = {"Authorization": f"Bearer {raw_key}"}
                assert client.get("/api/settings", headers=headers).status_code == 200
                assert mgr.revoke_key(key_id) is True
                assert client.get("/api/settings", headers=headers).status_code == 401

    def test_storage_static_mount_removed(self, client):
        res = client.get("/storage/anything.png")
        assert res.status_code == 404

    def test_tool_registry_rejects_chat_only_scope(self):
        from modules.agent.tool_registry import StructuredToolRegistry
        reg = StructuredToolRegistry()
        reg.register("echo", "echo", lambda text="ok": text)
        ok_res = reg.execute("echo", {"text": "hi"}, granted_scopes=["chat", "tools"])
        assert ok_res.success is True
        denied_res = reg.execute("echo", {"text": "hi"}, granted_scopes=["chat"])
        assert denied_res.success is False
        assert "Forbidden" in denied_res.error

    def test_ws_ticket_single_use_and_auth(self, client, tmp_path):
        from starlette.websockets import WebSocketDisconnect
        from server.api_keys import APIKeyManager

        with patch("server.api_keys.DB_PATH", tmp_path / "ws_keys.sqlite"):
            mgr = APIKeyManager()
            created = mgr.create_key("ws-chat", ["chat"])
            raw_key = created["key"]

            async def _accept_ws(w, s):
                await w.accept()

            mock_rt = MagicMock()
            mock_rt.key_mgr = mgr
            mock_rt.manager.connect = AsyncMock(side_effect=_accept_ws)
            mock_rt.manager.disconnect = MagicMock()
            mock_rt.session_db.create_session = MagicMock()

            with patch("server.api_server.get_runtime", return_value=mock_rt):
                app.state.jarvis = mock_rt
                # Issue single-use session-bound ticket with managed API key
                t_res = client.post("/api/ws/ticket?session_id=s1", headers={"Authorization": f"Bearer {raw_key}"})
                assert t_res.status_code == 200
                ticket = t_res.json()["ticket"]

                # Connect with ticket to bound session succeeds
                with client.websocket_connect(f"/ws/s1?ticket={ticket}") as ws:
                    ws.send_json({"type": "ping"})
                    assert ws.receive_json() == {"type": "pong"}

                # Replaying same ticket is rejected (1008)
                with pytest.raises(WebSocketDisconnect):
                    with client.websocket_connect(f"/ws/s1?ticket={ticket}"):
                        pass

                # Session binding: ticket for s1 rejected on s2
                t_res2 = client.post("/api/ws/ticket?session_id=s1", headers={"Authorization": f"Bearer {raw_key}"})
                ticket2 = t_res2.json()["ticket"]
                with pytest.raises(WebSocketDisconnect):
                    with client.websocket_connect(f"/ws/s2?ticket={ticket2}"):
                        pass

                # Expired ticket rejected
                expired_ticket = mgr.issue_ws_ticket(
                    {"auth_type": "api_key", "key_id": "k", "permissions": ["chat"]},
                    session_id="s1",
                    ttl_seconds=1,
                )
                with patch("server.api_keys.time.time", return_value=9999999999.0):
                    with pytest.raises(WebSocketDisconnect):
                        with client.websocket_connect(f"/ws/s1?ticket={expired_ticket}"):
                            pass

                # Long-lived credentials in WebSocket URLs rejected
                with pytest.raises(WebSocketDisconnect):
                    with client.websocket_connect(f"/ws/s1?token={LOCAL_AUTH_TOKEN}"):
                        pass
                with pytest.raises(WebSocketDisconnect):
                    with client.websocket_connect(f"/ws/s1?token={raw_key}"):
                        pass
                with pytest.raises(WebSocketDisconnect):
                    with client.websocket_connect(f"/ws/s1?api_key={raw_key}"):
                        pass

    def test_ssrf_private_ip_redirect_blocked(self):
        from modules.agent.tool_registry import validate_public_http_url
        with pytest.raises(ValueError, match="Blocked SSRF"):
            validate_public_http_url("http://127.0.0.1:8080/secret")

        # Redirect from public IP to private IP must also be blocked
        redirect_resp = MagicMock(is_redirect=True, is_permanent_redirect=False, status_code=302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        with patch("socket.getaddrinfo", side_effect=[
            [(2, 1, 6, "", ("93.184.216.34", 80))],
            [(2, 1, 6, "", ("169.254.169.254", 80))],
        ]), patch("requests.head", return_value=redirect_resp):
            with pytest.raises(ValueError, match="Blocked SSRF"):
                validate_public_http_url("http://example.com/redirect")

