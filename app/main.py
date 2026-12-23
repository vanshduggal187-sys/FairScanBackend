"""FastAPI entry point:  uvicorn app.main:app

FairScanApplication is the only place that wires the layers together: it loads
the YAML queries, opens the database pool, builds the services once and mounts
the controllers.

Endpoints, services and repositories are plain `def` (FastAPI runs each request
on a worker thread). lifespan is the only async function, because FastAPI
requires its startup / shutdown hook to be an async context manager.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.api import ApiRouter
from app.api.errors import ErrorHandlers
from app.api.verify_page import VerifyPageController
from app.core.config import HttpSettings, Settings
from app.database import Database, DatabaseBusyError, DatabaseUnavailableError, QueryLoader
from app.services import ServiceContainer


class FairScanApplication:
    def __init__(self, settings: Settings | None = None, http: HttpSettings | None = None) -> None:
        self._settings = settings  # read from .env at startup when not given
        self._http = http or HttpSettings()
        self._errors = ErrorHandlers(
            busy_errors=[DatabaseBusyError],
            unavailable_errors=[DatabaseUnavailableError],
        )

    def build(self) -> FastAPI:
        app = FastAPI(title="FairScan API", version="0.1.0", lifespan=self.lifespan)
        app.include_router(ApiRouter().router)
        app.include_router(VerifyPageController().router)  # /v/<token>, the link printed in every QR
        self._errors.register(app)
        self._add_middleware(app)
        return app

    def _add_middleware(self, app: FastAPI) -> None:
        if self._http.origins:
            app.add_middleware(
                CORSMiddleware,
                allow_origins=self._http.origins,
                allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
                expose_headers=["Retry-After", "Content-Disposition", "X-Job-Id", "X-Job-Reference"],
                max_age=600,
            )
        if self._http.proxies:  # added last, so it runs first: everything after it sees the visitor's IP
            app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=self._http.proxies)

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        settings = self.settings()
        db = self.database(settings)
        db.connect()  # opens min_size warm connections before the first request (blocks only at startup)
        app.state.settings = settings
        app.state.db = db
        app.state.services = ServiceContainer(db, settings)
        try:
            yield
        finally:
            db.close()

    def settings(self) -> Settings:
        return self._settings or Settings()  # type: ignore[call-arg]  # values come from the environment

    def database(self, settings: Settings) -> Database:
        """The connection pool, not yet connected. Also used by scripts/ to run the services."""
        return Database(
            settings.database_url.get_secret_value(),
            QueryLoader().load(),  # fails fast on a broken YAML file
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
            max_idle_seconds=settings.db_pool_max_idle_seconds,
            statement_cache_size=settings.db_statement_cache_size,
            ssl=settings.db_ssl,
            acquire_timeout_seconds=settings.db_acquire_timeout_seconds,
            max_lifetime_seconds=settings.db_pool_max_lifetime_seconds,
            check_idle_seconds=settings.db_check_idle_seconds,
            statement_timeout_seconds=settings.db_statement_timeout_seconds,
            idle_in_transaction_timeout_seconds=settings.db_idle_in_transaction_timeout_seconds,
        )


app = FairScanApplication().build()
