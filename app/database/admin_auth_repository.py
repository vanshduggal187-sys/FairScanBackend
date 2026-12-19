from ipaddress import IPv4Address, IPv6Address
from typing import Any
from uuid import UUID

from app.database.base_repository import BaseRepository


class AdminAuthRepository(BaseRepository):
    """platform_admins and their user_sessions. Every method is one database round trip."""

    def create_admin(
        self,
        *,
        first_name: str,
        last_name: str,
        full_name: str,
        phone: str,
        email: str,
        role: str,
        password_hash: str,
        ip_address: IPv4Address | IPv6Address | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        """The new account plus `email_taken` / `phone_taken`.

        `platform_admin_id` is None when the email or phone is already in use: no account was created.
        """
        row = self._db.fetch_one(
            "admin_auth.create_admin",
            first_name=first_name,
            last_name=last_name,
            full_name=full_name,
            phone=phone,
            email=email,
            role=role,
            password_hash=password_hash,
            ip_address=ip_address,
            request_id=request_id,
        )
        if row is None:  # the query always returns exactly one row
            raise RuntimeError("admin_auth.create_admin returned no row")
        return row

    def find_for_login(
        self, *, email: str, ip_network: str | None, max_attempts: int, lock_seconds: int, known_seconds: int
    ) -> dict[str, Any] | None:
        """The account, with `is_locked` (for this client) and `lock_exempt`: whether the client's network
        is one the owner logged in from lately and has wrong passwords left of its own."""
        return self._db.fetch_one(
            "admin_auth.find_for_login",
            email=email,
            ip_network=ip_network,
            max_attempts=max_attempts,
            lock_seconds=lock_seconds,
            known_seconds=known_seconds,
        )

    def record_failed_login(
        self,
        *,
        platform_admin_id: UUID | None,
        lock_exempt: bool,
        max_attempts: int,
        lock_seconds: int,
        ip_address: IPv4Address | IPv6Address | None,
        request_id: str | None,
    ) -> None:
        self._db.execute(
            "admin_auth.record_failed_login",
            platform_admin_id=platform_admin_id,
            lock_exempt=lock_exempt,
            max_attempts=max_attempts,
            lock_seconds=lock_seconds,
            ip_address=ip_address,
            request_id=request_id,
        )

    def start_session(
        self,
        *,
        platform_admin_id: UUID,
        password_hash: str,
        lock_exempt: bool,
        ip_network: str | None,
        max_attempts: int,
        lock_seconds: int,
        session_id: UUID,
        refresh_token_hash: str,
        session_seconds: int,
        ip_address: IPv4Address | IPv6Address | None,
        user_agent: str | None,
        request_id: str | None,
    ) -> dict[str, Any] | None:
        """The account and its new session, or None when it may no longer log in."""
        return self._db.fetch_one(
            "admin_auth.start_session",
            platform_admin_id=platform_admin_id,
            password_hash=password_hash,
            lock_exempt=lock_exempt,
            ip_network=ip_network,
            max_attempts=max_attempts,
            lock_seconds=lock_seconds,
            session_id=session_id,
            refresh_token_hash=refresh_token_hash,
            session_seconds=session_seconds,
            ip_address=ip_address,
            user_agent=user_agent,
            request_id=request_id,
        )

    def rotate_session(
        self,
        *,
        session_id: UUID,
        old_token_hash: str,
        new_token_hash: str,
        ip_address: IPv4Address | IPv6Address | None,
        request_id: str | None,
    ) -> dict[str, Any] | None:
        """The account and its session with the new token, or None when the old token is not valid."""
        return self._db.fetch_one(
            "admin_auth.rotate_session",
            session_id=session_id,
            old_token_hash=old_token_hash,
            new_token_hash=new_token_hash,
            ip_address=ip_address,
            request_id=request_id,
        )

    def end_session(
        self,
        *,
        session_id: UUID,
        ip_address: IPv4Address | IPv6Address | None,
        request_id: str | None,
    ) -> None:
        """Revoke the session; does nothing when it has already ended."""
        self._db.execute(
            "admin_auth.end_session",
            session_id=session_id,
            ip_address=ip_address,
            request_id=request_id,
        )
