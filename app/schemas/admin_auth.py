import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, SecretStr


class FieldRules:
    """Cleans and checks single fields; the messages are shown to the person signing up."""

    _EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")
    _PHONE = re.compile(r"\+[1-9][0-9]{7,14}")
    _PHONE_SEPARATORS = re.compile(r"[\s().-]")

    def trim(self, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    def name(self, value: str) -> str:
        if not value.isprintable():
            raise ValueError("Use letters, spaces and normal punctuation only.")
        return value

    def email(self, value: str) -> str:
        value = value.lower()
        if not self._EMAIL.fullmatch(value):
            raise ValueError("Enter a valid email address.")
        return value

    def phone(self, value: str) -> str:
        value = self._PHONE_SEPARATORS.sub("", value)
        if not self._PHONE.fullmatch(value):
            raise ValueError("Enter the phone number with its country code, for example +919876543210.")
        return value


rules = FieldRules()

Name = Annotated[str, BeforeValidator(rules.trim), Field(min_length=1, max_length=99), AfterValidator(rules.name)]
Email = Annotated[str, BeforeValidator(rules.trim), Field(max_length=254), AfterValidator(rules.email)]
Phone = Annotated[str, BeforeValidator(rules.trim), Field(max_length=30), AfterValidator(rules.phone)]


class AdminSignupRequest(BaseModel):
    first_name: Name = Field(examples=["Asha"])
    last_name: Name = Field(examples=["Verma"])
    phone_number: Phone = Field(examples=["+919876543210"])
    email: Email = Field(examples=["asha@fairscans.com"])
    password: SecretStr = Field(min_length=12, max_length=128, examples=["choose-a-long-password"])


class AdminLoginRequest(BaseModel):
    email: Email = Field(examples=["asha@fairscans.com"])
    password: SecretStr = Field(min_length=1, max_length=128, examples=["choose-a-long-password"])


class AdminRefreshRequest(BaseModel):
    refresh_token: SecretStr = Field(min_length=1, max_length=200)


class AdminProfile(BaseModel):
    platform_admin_id: UUID
    first_name: str | None
    last_name: str | None
    email: str
    phone_number: str | None
    role: str
    status: str
    created_at: datetime


class AdminPrincipal(BaseModel):
    """The admin a valid access token belongs to."""

    platform_admin_id: UUID
    session_id: UUID
    role: str


class AdminTokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int  # seconds until the access token expires
    refresh_token: str
    refresh_expires_at: datetime  # end of the session; refreshing does not extend it
    admin: AdminProfile
