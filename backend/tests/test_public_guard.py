"""Public-demo guard: rate limits, persisted daily caps, paid-image caps and protected shared projects."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import public
from app.config import get_settings
from app.main import app
from app.schemas import Project, UsageCounter

client = TestClient(app)


@pytest.fixture
def public_on(monkeypatch, isolated):
    s = get_settings()
    monkeypatch.setattr(s, "public_mode", True)
    monkeypatch.setattr(s, "admin_key", "admin-secret")
    public._windows.clear()
    yield s
    public._windows.clear()


def test_guard_inactive_without_public_mode(isolated):
    assert not get_settings().public_mode
    p = Project(name="S", kind="sample")
    isolated.put(p)
    assert client.delete(f"/api/projects/{p.id}").status_code == 204


def test_admin_only_endpoints(public_on):
    assert client.post("/api/agents/evaluate").status_code == 403
    assert client.post("/api/evaluation/run").status_code == 403
    assert client.post("/api/agents/evaluate", headers={"X-Admin-Key": "wrong"}).status_code == 403


def test_shared_projects_protected_user_projects_deletable(public_on, isolated):
    sample, mine = Project(name="S", kind="sample"), Project(name="Mine")
    isolated.put_many([sample, mine])
    assert client.delete(f"/api/projects/{sample.id}").status_code == 403
    assert client.delete(f"/api/projects/{mine.id}").status_code == 204
    assert client.delete(f"/api/projects/{sample.id}", headers={"X-Admin-Key": "admin-secret"}).status_code == 204


def test_costly_requests_limited_per_client(public_on, monkeypatch, isolated):
    monkeypatch.setattr(public_on, "public_costly_per_hour", 2)
    p = Project(name="Mine")
    isolated.put(p)
    codes = [client.post(f"/api/projects/{p.id}/audits", json={}, headers={"X-Forwarded-For": "1.2.3.4"}).status_code
             for _ in range(3)]
    assert codes[:2] != [429, 429] and codes[2] == 429
    # another client is unaffected; a client-supplied left-hand entry does not change identity
    assert client.post(f"/api/projects/{p.id}/audits", json={},
                       headers={"X-Forwarded-For": "1.2.3.4, 5.6.7.8"}).status_code != 429
    # reads are never limited
    assert client.get(f"/api/projects/{p.id}").status_code == 200


def test_daily_cap_is_persisted(public_on, monkeypatch, isolated):
    monkeypatch.setattr(public_on, "public_costly_per_day", 1)
    p = Project(name="Mine")
    isolated.put(p)
    assert client.post(f"/api/projects/{p.id}/audits", json={}).status_code != 429
    public._windows.clear()  # simulate an instance restart: in-memory windows are gone
    r = client.post(f"/api/projects/{p.id}/audits", json={})
    assert r.status_code == 429 and "daily limit" in r.json()["detail"]
    assert public.daily_usage(isolated)["costly_requests"] == 1
    assert len(isolated.list(UsageCounter)) == 1


def test_write_rate_limit(public_on, monkeypatch, isolated):
    monkeypatch.setattr(public_on, "public_writes_per_minute", 3)
    p = Project(name="Mine")
    isolated.put(p)
    codes = [client.patch(f"/api/projects/{p.id}/records/missing", json={}).status_code for _ in range(4)]
    assert 429 not in codes[:3] and codes[3] == 429


def test_paid_image_caps(public_on, monkeypatch, isolated):
    monkeypatch.setattr(public_on, "public_paid_images_per_batch", 4)
    monkeypatch.setattr(public_on, "public_paid_images_per_day", 6)
    with pytest.raises(HTTPException) as exc:
        public.check_paid_images(isolated, 5)
    assert exc.value.status_code == 400
    public.check_paid_images(isolated, 4)
    with pytest.raises(HTTPException) as exc:
        public.check_paid_images(isolated, 4)
    assert exc.value.status_code == 429
    public.check_paid_images(isolated, 2)
    assert public.daily_usage(isolated)["paid_images"] == 6


def test_status_reports_public_limits(public_on):
    body = client.get("/api/system/status").json()
    assert body["public_demo"]["enabled"] is True and body["public_demo"]["paid_images_per_day"] == 40
