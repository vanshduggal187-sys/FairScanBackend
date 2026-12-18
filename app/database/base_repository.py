from app.database.connection import Database


class BaseRepository:
    """Parent of every repository: holds the Database that runs named queries.

    Subclasses only call self._db.fetch_one / fetch_all / fetch_value / execute
    with a query name from app/queries; they never hold SQL text.
    """

    def __init__(self, db: Database) -> None:
        self._db = db
