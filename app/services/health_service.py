import logging

from app.database import DatabaseBusyError, HealthRepository
from app.schemas.common import HealthResponse
from app.services.errors import ServiceUnavailableError

log = logging.getLogger(__name__)


class HealthService:
    def __init__(self, health: HealthRepository) -> None:
        self._health = health

    def check(self) -> HealthResponse:
        try:
            ok = self._health.ping()
        except DatabaseBusyError:
            raise  # reachable but every connection is in use: 503 SERVICE_BUSY, not "not reachable"
        except Exception:  # any driver or network error means "not reachable"
            log.exception("database health check failed")
            ok = False
        if not ok:
            raise ServiceUnavailableError("The database is not reachable.")
        return HealthResponse(status="ok", database="ok")
