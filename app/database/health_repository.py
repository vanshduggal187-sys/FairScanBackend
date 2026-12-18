from app.database.base_repository import BaseRepository


class HealthRepository(BaseRepository):
    MAX_WAIT_SECONDS = 3.0  # monitoring gives up soon, so never wait the full acquire timeout

    def ping(self) -> bool:
        with self._db.waiting_at_most(self.MAX_WAIT_SECONDS):
            return self._db.fetch_value("health.ping") == 1
