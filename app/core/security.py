"""Hashing and tokens: label tokens, passwords, access tokens and refresh tokens."""

import base64
import hashlib
import hmac
import secrets
import time
from typing import Any
from uuid import UUID

import bcrypt
import jwt


class TokenHasher:
    """token_hash = HMAC-SHA256(pepper, token), as 64 lowercase hex characters.

    The key bytes are prepared once; hashing uses the one-shot C implementation
    (hmac.digest), which is the fastest path in the standard library.
    """

    def __init__(self, pepper: str) -> None:
        self._key = pepper.encode("utf-8")

    def hash(self, token: str) -> str:
        return hmac.digest(self._key, token.encode("utf-8"), "sha256").hex()


class LabelTokenGenerator:
    """The secret inside each printed QR: 128 random bits as 22 URL-safe characters (HLD 6.1).

    Only its hash is stored, so a token can never be recovered from the database.
    """

    TOKEN_BYTES = 16

    def new_token(self) -> str:
        return secrets.token_urlsafe(self.TOKEN_BYTES)


class PasswordHasher:
    """password_hash = bcrypt(HMAC-SHA256(secret key, password)).

    The SHA-256 step needs the secret key, so a leaked database alone is not enough to
    guess passwords. It also gives bcrypt a fixed 44 characters: bcrypt accepts at most 72
    bytes. bcrypt adds a random salt and is slow on purpose. Hashes are one-way: a password
    is checked by hashing it again, never by decoding the stored hash.
    """

    def __init__(self, secret_key: str, *, rounds: int) -> None:
        self._key = secret_key.encode("utf-8")
        self._rounds = rounds
        self._unmatchable = self.hash(secrets.token_urlsafe(32))

    def hash(self, password: str) -> str:
        return bcrypt.hashpw(self._digest(password), bcrypt.gensalt(self._rounds)).decode("ascii")

    def verify(self, password: str, password_hash: str | None) -> bool:
        """Takes the same time with no hash (unknown account), so timing does not reveal accounts."""
        matches = bcrypt.checkpw(self._digest(password), (password_hash or self._unmatchable).encode("ascii"))
        return matches and password_hash is not None

    def _digest(self, password: str) -> bytes:
        return base64.b64encode(hmac.digest(self._key, password.encode("utf-8"), "sha256"))


class AccessTokenIssuer:
    """Short-lived JWT signed with HS256."""

    ALGORITHM = "HS256"

    def __init__(self, secret_key: str, *, lifetime_seconds: int) -> None:
        self._key = secret_key
        self.lifetime_seconds = lifetime_seconds

    def issue(self, *, user_id: UUID, user_type: str, session_id: UUID, role: str) -> str:
        now = int(time.time())
        claims = {
            "sub": str(user_id),
            "typ": user_type,
            "sid": str(session_id),
            "role": role,
            "iat": now,
            "exp": now + self.lifetime_seconds,
        }
        return jwt.encode(claims, self._key, algorithm=self.ALGORITHM)

    def read(self, token: str) -> dict[str, Any] | None:
        """The claims of a token signed here that has not expired, or None for any other token."""
        try:
            return jwt.decode(
                token,
                self._key,
                algorithms=[self.ALGORITHM],  # never trust the algorithm named in the token
                options={"require": ["sub", "typ", "sid", "role", "iat", "exp"]},
            )
        except jwt.InvalidTokenError:
            return None


class RefreshTokenCodec:
    """Refresh token = "<session id>.<256-bit random value>.<signature>"; the database keeps only its SHA-256.

    The session id lets an already used token be traced to its session, which is then revoked.
    The signature proves the token was issued here: the session id is not secret (it is in every
    access token), so without it anyone could end a session by sending a made-up token.
    """

    def __init__(self, secret_key: str) -> None:
        self._key = secret_key.encode("utf-8")

    def generate(self, session_id: UUID) -> str:
        payload = f"{session_id}.{secrets.token_urlsafe(32)}"
        return f"{payload}.{self._signature(payload)}"

    def session_id(self, token: str) -> UUID | None:
        """The session the token belongs to, or None when it is not a token we issued."""
        if not token.isascii():  # ours are always ASCII; other text (even a lone surrogate) is simply not ours
            return None
        payload, _, signature = token.rpartition(".")
        if not hmac.compare_digest(signature.encode("ascii"), self._signature(payload).encode("ascii")):
            return None
        try:
            return UUID(payload.partition(".")[0])
        except ValueError:  # signed by us but not our layout: only possible if the key was reused elsewhere
            return None

    def hash(self, token: str) -> str:
        # "surrogatepass": any text a client sends hashes without error; it just matches no stored token
        return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()

    def _signature(self, payload: str) -> str:
        # The prefix keeps this signature apart from the JWTs signed with the same key.
        digest = hmac.digest(self._key, f"refresh-token:{payload}".encode("ascii"), "sha256")
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
