"""A brand's customer portal users, as the company page of the admin panel lists them.

Every field sent is named here: the password hash, failed login count and who invited them never reach the JSON.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.schemas.companies import Cursor, OptionalSearch
from app.schemas.text_rules import BlankAsMissing

CustomerRole = Literal["CUSTOMER_ADMIN", "CUSTOMER_MANAGER", "CUSTOMER_VIEWER"]
CustomerUserStatus = Literal["INVITED", "ACTIVE", "DISABLED"]
blank = BlankAsMissing()  # "All roles" / "All statuses" may be sent as an empty value


class CustomerUserQuery(BaseModel):
    """Filters for one brand's user list. Leave a filter out, or send it empty, to get every value."""

    model_config = ConfigDict(extra="forbid")

    q: OptionalSearch = Field(default=None, description="Part of the name or email")
    status: Annotated[CustomerUserStatus | None, BeforeValidator(blank)] = None
    role: Annotated[CustomerRole | None, BeforeValidator(blank)] = None
    limit: int = Field(default=15, ge=1, le=100)
    cursor: Cursor | None = None


class CustomerUserItem(BaseModel):
    customer_user_id: UUID
    brand_id: UUID
    full_name: str
    email: str
    phone: str | None
    designation: str | None
    role: str  # CUSTOMER_ADMIN, CUSTOMER_MANAGER or CUSTOMER_VIEWER
    status: str  # INVITED until the invite is used, ACTIVE, or DISABLED
    last_login_at: datetime | None
    created_at: datetime
    locked_until: datetime | None = Field(description="Set only while login is locked after wrong passwords")


class CustomerUserListResponse(BaseModel):
    items: list[CustomerUserItem]
    next_cursor: str | None  # pass it as `cursor` to get the next page; None on the last page
