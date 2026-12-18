import ipaddress
from dataclasses import dataclass
from typing import ClassVar


@dataclass(frozen=True, slots=True)
class RequestContext:
    """What the api knows about the request besides its body."""

    MAX_USER_AGENT_LENGTH: ClassVar[int] = 512

    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None

    @property
    def parsed_ip(self) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
        """The client IP, or None when the server reports something that is not an IP."""
        if not self.ip_address:
            return None
        try:
            ip = ipaddress.ip_address(self.ip_address)
        except ValueError:
            return None
        # A dual-stack socket (or proxy) reports IPv4 visitors as ::ffff:a.b.c.d. Left as IPv6, every
        # IPv4 visitor would fall in the same /64 (::/64) and share one rate limit.
        if ip.version == 6 and ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        return ip

    @property
    def trimmed_user_agent(self) -> str | None:
        return self.user_agent[: self.MAX_USER_AGENT_LENGTH] if self.user_agent else None
