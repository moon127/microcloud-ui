"""Kubernetes in the app (D105, dev1): on only as switched, then wired to the app's
hooks; off, none of its API (review)."""

import httpx

from mcui.alerts import rules
from mcui.config import Settings
from mcui.main import create_app
from mcui.services import build_services
from tests.conftest import fast_store


def app_with(tmp_path, features):
    settings = Settings(
        server={"data_dir": str(tmp_path), "secure_cookies": False},
        experimental={"features": features},
    )
    services = build_services(settings, store=fast_store())
    return create_app(services=services, static_dir=None), services


async def test_off_has_no_api(tmp_path):
    app, services = app_with(tmp_path, [])
    assert services.kubernetes is None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        assert (await c.get("/api/kubernetes/clusters")).status_code == 404
        assert (await c.get("/api/health")).json()["kubernetes"] is False


async def test_on_is_wired_to_the_apps_hooks(tmp_path, monkeypatch):
    app, services = app_with(tmp_path, ["k3s"])
    k = services.kubernetes
    assert k is not None
    # start/stop and the alerts rule walk the experimental features until dev3
    assert services.experimental["k3s"] is k
    seen = []

    async def alerts(ctx):
        seen.append(ctx)
        return []

    monkeypatch.setattr(k, "alerts", alerts)

    class Ctx:
        unknown: set = set()

    Ctx.services = services
    assert await rules.experimental(Ctx()) == [] and seen
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        assert (await c.get("/api/health")).json()["kubernetes"] is True
        assert (await c.get("/api/kubernetes/clusters")).status_code == 401  # mounted
