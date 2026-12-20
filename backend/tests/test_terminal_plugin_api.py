"""The terminal plugin's endpoints, through the real secret and permission check (_terminal_caller)."""
from types import SimpleNamespace as NS

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from netsync import terminal
from netsync.db import get_session
from netsync.tools import api, remote

AUTH = {"Authorization": f"Bearer {remote.SECRET_PREFIX}abc"}


class FakeSession:
    def __init__(self, plugin=None, users=(), row=None, user=None):
        self.plugin, self.users, self.row = plugin or user, users, row

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def scalar(self, _stmt):
        return self.plugin

    async def scalars(self, _stmt):
        return self.users

    async def get(self, _model, _id):
        return self.row

    async def commit(self):
        pass


def client(monkeypatch, plugin, **data):
    monkeypatch.setattr(api, "SessionLocal", lambda: FakeSession(plugin))
    app = FastAPI()
    app.include_router(terminal.router)
    app.dependency_overrides[get_session] = lambda: FakeSession(**data)
    return TestClient(app)


def plugin(*granted):
    return NS(name="ssh", enabled=True, granted=list(granted))


def test_accounts_lists_active_users(monkeypatch):
    c = client(monkeypatch, plugin("terminal"), users=[NS(username="Bob"), NS(username="alice")])
    r = c.get("/plugin-api/terminal/accounts", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"accounts": ["ns-alice", "ns-bob"]}


def test_session_report_is_saved(monkeypatch):
    row = NS(status="issued", connected_at=None)
    c = client(monkeypatch, plugin("terminal"), row=row)
    r = c.patch("/plugin-api/terminal/sessions/s1", headers=AUTH, json={"status": "connected"})
    assert r.status_code == 200
    assert row.status == "connected" and row.connected_at is not None


def test_bastion_login_reaches_the_password_check(monkeypatch):
    monkeypatch.setattr(terminal, "_failures", {})
    c = client(monkeypatch, plugin("terminal"))
    r = c.post("/plugin-api/terminal/bastion", headers=AUTH, json={"username": "x", "password": "y", "target": "z"})
    assert r.status_code == 401 and r.json()["detail"] == "Wrong user name or password"


def test_bastion_is_no_way_around_two_factor_login(monkeypatch):
    from netsync.security import hash_password

    monkeypatch.setattr(terminal, "_failures", {})
    user = NS(username="bob", is_active=True, password_hash=hash_password("right"), totp_enabled=True)
    c = client(monkeypatch, plugin("terminal"), user=user)
    login = {"username": "bob", "target": "z"}
    r = c.post("/plugin-api/terminal/bastion", headers=AUTH, json={**login, "password": "right"})
    assert r.status_code == 403 and "Two-factor" in r.json()["detail"]
    r = c.post("/plugin-api/terminal/bastion", headers=AUTH, json={**login, "password": "wrong"})
    assert r.status_code == 401  # says nothing about two-factor login without the password


@pytest.mark.parametrize("found,headers,code", [
    (plugin("terminal"), {}, 401), (None, AUTH, 401), (plugin("events"), AUTH, 403)])
def test_other_callers_are_refused(monkeypatch, found, headers, code):
    assert client(monkeypatch, found).get("/plugin-api/terminal/accounts", headers=headers).status_code == code
