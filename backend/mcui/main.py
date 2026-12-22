"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from mcui import __version__, ceph_maintenance, experimental, instance, kubernetes, replication
from mcui.api import (
    acls,
    admin_settings,
    alerts,
    auth,
    backups,
    catalog,
    ceph,
    cluster,
    files,
    host_devices,
    hosts,
    instances,
    loadbalancers,
    manage,
    metrics,
    networks,
    notify,
    oidc,
    ops,
    ovn,
    peers,
    placement,
    registries,
    storage,
    streams,
    volume_backups,
    volumes,
)
from mcui.config import Settings, load_settings
from mcui.lxd.client import LXDError, LXDUnavailable, UnsafePath
from mcui.services import Services, build_services

_HERE = Path(__file__).resolve().parent
REPO_STATIC_DIR = _HERE.parent.parent / "frontend" / "dist"  # a checkout after `make build`
PACKAGED_STATIC_DIR = _HERE / "static"  # inside the wheel (`make dist`, D63)


def security_headers_for(request: Request) -> dict[str, str]:
    """A second layer if a cross-site scripting bug ever appears, and no framing (D88).
    Inline styles stay allowed (React ``style`` props); the SPICE console plays its
    video and audio from blob: URLs; websockets only to this host."""
    host = request.headers.get("host", "")
    ws = f" wss://{host} ws://{host}" if host else ""
    headers = {
        "Content-Security-Policy": (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; "
            f"connect-src 'self'{ws}; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'"
        ),
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "same-origin",
    }
    if request.url.scheme == "https":
        headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/template-icons/"):
        # pictures only: an icon opened on its own can run nothing and fetch nothing
        # (app templates' icons, D116 review)
        headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        )
    return headers


def default_static_dir(repo: Path = REPO_STATIC_DIR, packaged: Path = PACKAGED_STATIC_DIR) -> Path:
    """The built SPA: a checkout's frontend/dist, else the copy shipped in the wheel."""
    return repo if (repo / "index.html").is_file() else packaged


DEFAULT_STATIC_DIR = default_static_dir()


def create_app(
    settings: Settings | None = None,
    *,
    services: Services | None = None,
    static_dir: Path | None = DEFAULT_STATIC_DIR,
) -> FastAPI:
    """Build the app. Serves the built SPA from ``static_dir`` when it exists.

    With no arguments, settings come from ``$MCUI_CONFIG`` (see ``mcui serve``).
    """
    if services is None:
        services = build_services(settings or load_settings())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await services.start()
        yield
        await services.aclose()

    app = FastAPI(title="microcloud-ui", version=__version__, lifespan=lifespan)
    app.state.services = services
    app.state.restricted_cache = {}  # project -> (checked at, its config)

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.update(security_headers_for(request))
        return response

    @app.exception_handler(UnsafePath)
    async def unsafe_path(_: Request, exc: UnsafePath) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(LXDError)
    async def lxd_error(_: Request, exc: LXDError) -> JSONResponse:
        # LXD's "not found" is the caller's (a 404), not the server failing (a 502)
        if isinstance(exc, LXDUnavailable):
            status = 503
        elif exc.status == 404:
            status = 404
        else:
            status = 502
        return JSONResponse({"detail": f"LXD: {exc}"}, status_code=status)

    @app.get("/api/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "version": __version__,
            "lxd_configured": services.lxd is not None,
            # shown on the sign-in page and in the tab's title (D100)
            "name": instance.name(services.store),
            # their pages are shown only when on (D101)
            "experimental": trying,
            # Kubernetes (beta, D105): its pages are shown only when it's on
            "kubernetes": kubernetes.switch.is_on(services),
            # Ceph maintenance (beta, D111): its tab is shown only when it's on
            "ceph_maintenance": ceph_maintenance.switch.is_on(services),
            # Disaster recovery (beta, D114): its page is shown only when it's on
            "replication": replication.switch.is_on(services),
        }

    app.include_router(auth.router)
    app.include_router(cluster.router)
    app.include_router(metrics.router)
    app.include_router(ops.router)
    app.include_router(instances.router)
    app.include_router(catalog.router)
    app.include_router(streams.router)
    app.include_router(files.router)
    app.include_router(host_devices.router)
    app.include_router(backups.router)
    app.include_router(manage.router)
    app.include_router(networks.router)
    app.include_router(acls.router)
    app.include_router(loadbalancers.router)
    app.include_router(peers.router)
    app.include_router(placement.router)
    app.include_router(registries.router)
    app.include_router(admin_settings.router)
    app.include_router(alerts.router)
    app.include_router(notify.router)
    app.include_router(oidc.router)
    app.include_router(storage.router)
    app.include_router(volumes.router)
    app.include_router(volume_backups.router)
    app.include_router(ceph.router)
    app.include_router(ovn.router)
    app.include_router(hosts.router)
    # switched-on experimental features only (D101); removed ones' tables dropped
    experimental.drop_withdrawn(services.store.db)
    trying = experimental.mount(app, services)
    # Kubernetes (beta, D105): always there, answering only when switched on (Settings)
    kubernetes.setup(services)
    app.include_router(kubernetes.router, dependencies=kubernetes.ON)
    app.include_router(kubernetes.switch.router)
    if kubernetes.switch.is_on(services):
        logging.getLogger(__name__).info("Kubernetes (beta) is on")
    # Ceph maintenance (beta, D111): the same, its switch also on Settings
    ceph_maintenance.setup(services)
    app.include_router(ceph_maintenance.router, dependencies=ceph_maintenance.ON)
    app.include_router(ceph_maintenance.switch.router)
    # Disaster recovery (beta, D114): the same
    replication.setup(services)
    for r in replication.ROUTERS:
        app.include_router(r, dependencies=replication.ON)
    app.include_router(replication.switch.router)

    if static_dir is not None and (static_dir / "index.html").is_file():
        root = static_dir.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            if path.startswith("api/"):
                raise HTTPException(status_code=404)
            candidate = (root / path).resolve()
            page = root / "index.html"
            if (
                path
                and candidate.is_file()
                and candidate.is_relative_to(root)
                and candidate != page
            ):
                return FileResponse(candidate)
            # asked again each time (revalidated, cheap): a cached one would name an older
            # build's scripts after an upgrade; the assets themselves have hashed names
            return FileResponse(page, headers={"cache-control": "no-cache"})

    return app
