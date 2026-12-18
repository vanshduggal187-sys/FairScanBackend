class DatabaseBusyError(Exception):
    """No pooled connection became free in time, because other requests were using them.
    The api answers 503."""


class DatabaseUnavailableError(Exception):
    """The database did not answer: it cannot be reached, the connection was lost, or the
    statement was cancelled for running too long. The api answers 503."""
