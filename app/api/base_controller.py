from abc import ABC, abstractmethod
from uuid import uuid4

from fastapi import APIRouter, Request

from app.services import RequestContext


class BaseController(ABC):
    """One group of routes. Subclasses set `prefix` / `tags` and register their
    endpoints (bound methods, so they can use self) in register_routes()."""

    prefix: str = ""
    tags: tuple[str, ...] = ()

    MAX_REQUEST_ID_LENGTH = 64

    def __init__(self) -> None:
        self.router = APIRouter(prefix=self.prefix, tags=list(self.tags))
        self.register_routes()

    @abstractmethod
    def register_routes(self) -> None:
        """Add this controller's endpoints to self.router."""

    def request_context(self, request: Request) -> RequestContext:
        return RequestContext(
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            request_id=(request.headers.get("x-request-id") or uuid4().hex)[: self.MAX_REQUEST_ID_LENGTH],
        )
