"""Auth & RBAC integration tests (Phase 2).

Register/login/me run end-to-end against the real app and a real PostgreSQL
(the ``register`` endpoint commits through ``get_session``). ``require_role`` is
exercised both as a pure unit (via dependency override) and over the full stack
with a real token, proving role is enforced from the DB, not the token claim.
"""

from __future__ import annotations

import uuid

import httpx
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport

from app.api.deps import get_current_user, require_role
from app.main import app
from app.models import Role, User


def _unique_email() -> str:
    return f"test-{uuid.uuid4().hex}@example.com"


async def _aregister(client: httpx.AsyncClient, email: str, password: str = "supersecret1"):
    return await client.post("/auth/register", json={"email": email, "password": password})


async def _alogin(client: httpx.AsyncClient, email: str, password: str = "supersecret1"):
    return await client.post("/auth/login", json={"email": email, "password": password})


async def test_register_login_me_flow(async_client: httpx.AsyncClient) -> None:
    email = _unique_email()

    reg = await _aregister(async_client, email)
    assert reg.status_code == 201, reg.text
    body = reg.json()
    assert body["email"] == email
    assert body["role"] == "user"
    assert "id" in body and "created_at" in body
    assert "password" not in body and "password_hash" not in body

    login = await _alogin(async_client, email)
    assert login.status_code == 200, login.text
    token_body = login.json()
    token = token_body["access_token"]
    assert token_body["token_type"] == "bearer"
    assert token_body["expires_in"] > 0

    me = await async_client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    assert me.json()["email"] == email
    assert me.json()["role"] == "user"


def test_register_rejects_short_password() -> None:
    client = TestClient(app)
    resp = client.post("/auth/register", json={"email": _unique_email(), "password": "short"})
    assert resp.status_code == 422


async def test_register_duplicate_email_conflicts(async_client: httpx.AsyncClient) -> None:
    email = _unique_email()
    assert (await _aregister(async_client, email)).status_code == 201
    dup = await _aregister(async_client, email)
    assert dup.status_code == 409, dup.text


async def test_login_wrong_password_unauthorized(async_client: httpx.AsyncClient) -> None:
    email = _unique_email()
    assert (await _aregister(async_client, email)).status_code == 201
    bad = await _alogin(async_client, email, password="wrong-password")
    assert bad.status_code == 401


async def test_login_unknown_email_unauthorized(async_client: httpx.AsyncClient) -> None:
    bad = await _alogin(async_client, _unique_email())
    assert bad.status_code == 401


def test_me_without_token_unauthorized() -> None:
    client = TestClient(app)
    resp = client.get("/auth/me")
    assert resp.status_code == 401


def test_me_with_invalid_token_unauthorized() -> None:
    client = TestClient(app)
    resp = client.get("/auth/me", headers={"Authorization": "Bearer not-a-real-token"})
    assert resp.status_code == 401


# --- require_role -----------------------------------------------------------

_guard_app = FastAPI()


@_guard_app.get("/organizer-only", dependencies=[Depends(require_role(Role.organizer, Role.admin))])
async def _organizer_only() -> dict[str, bool]:
    return {"ok": True}


def _override_user(role: Role):
    async def _override() -> User:
        return User(id=uuid.uuid4(), email=f"{role}@example.com", password_hash="x", role=role)

    return _override


def test_require_role_allows_matching_role() -> None:
    _guard_app.dependency_overrides[get_current_user] = _override_user(Role.organizer)
    try:
        resp = TestClient(_guard_app).get("/organizer-only")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}
    finally:
        _guard_app.dependency_overrides.clear()


def test_require_role_forbids_other_role() -> None:
    _guard_app.dependency_overrides[get_current_user] = _override_user(Role.user)
    try:
        resp = TestClient(_guard_app).get("/organizer-only")
        assert resp.status_code == 403
    finally:
        _guard_app.dependency_overrides.clear()


async def test_require_role_real_token_user_forbidden(async_client: httpx.AsyncClient) -> None:
    """Full stack: a real user token is rejected by an organizer-only route,
    proving the role is read from the DB rather than trusted from the token."""
    email = _unique_email()
    assert (await _aregister(async_client, email)).status_code == 201
    token = (await _alogin(async_client, email)).json()["access_token"]

    guard_transport = ASGITransport(app=_guard_app)
    async with httpx.AsyncClient(
        transport=guard_transport, base_url="http://testserver"
    ) as guard_client:
        resp = await guard_client.get(
            "/organizer-only", headers={"Authorization": f"Bearer {token}"}
        )
    assert resp.status_code == 403
