from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field

from app.schemas.text_rules import StorableText


class DeviceRegisterRequest(BaseModel):
    # Random ID the verify page generates once and keeps in a cookie / localStorage.
    device_fingerprint: str = Field(min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    platform: Literal["ANDROID", "IOS", "WEB", "OTHER"] = "WEB"
    device_model: Annotated[str, Field(max_length=100), AfterValidator(StorableText())] | None = None
    app_version: Annotated[str, Field(max_length=30), AfterValidator(StorableText())] | None = None


class DeviceRegisterResponse(BaseModel):
    device_id: UUID
