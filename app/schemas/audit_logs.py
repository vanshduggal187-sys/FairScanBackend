"""The Audit Log screen: who did what, and when, across the admin panel.

Only super admins may read it: it holds other admins' emails, IP addresses and failed logins.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.schemas.batches import CalendarDate
from app.schemas.companies import Cursor
from app.schemas.scan_activity import rules as period_rules
from app.schemas.text_rules import BlankAsMissing

ActorType = Literal["PLATFORM_ADMIN", "CUSTOMER_USER", "CONSUMER", "SYSTEM"]


class AuditFilterRules:
    """Checks the free-text filters; the messages are shown next to the filter boxes."""

    def lowered(self, value: Any) -> Any:
        """Names are stored in lower case; "Code_Job.Create " typed in a box still finds code_job.create."""
        return value.strip().lower() if isinstance(value, str) else value

    def entity_id(self, value: str) -> str:
        """A record's key as the list shows it: a UUID, a number or a reference."""
        if not value.isprintable():
            raise ValueError("Use the record's id as the list shows it.")
        return value


rules = AuditFilterRules()
blank = BlankAsMissing()  # "All actions" / "All companies" in a filter box may be sent as an empty value

OptionalId = Annotated[UUID | None, BeforeValidator(blank)]
# dotted lower-case names such as "code_job.create"; any capitals typed are lowered before the check
ActionName = Annotated[
    str, StringConstraints(max_length=100, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$"), BeforeValidator(rules.lowered)
]
EntityType = Annotated[str, StringConstraints(max_length=50, pattern=r"^[a-z][a-z0-9_]*$"), BeforeValidator(rules.lowered)]
EntityId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100), AfterValidator(rules.entity_id)]


class AuditLogQuery(BaseModel):
    """Filters for the audit log. Leave a filter out, or send it empty, to get every value."""

    model_config = ConfigDict(extra="forbid")

    action: Annotated[ActionName | None, BeforeValidator(blank)] = Field(
        default=None, examples=["code_job.create"], description="One kind of action"
    )
    actor_type: Annotated[ActorType | None, BeforeValidator(blank)] = None
    actor_id: OptionalId = Field(default=None, description="Everything one admin (or user) did")
    brand_id: OptionalId = Field(default=None, description="Everything done for one company")
    entity_type: Annotated[EntityType | None, BeforeValidator(blank)] = Field(
        default=None, examples=["code_generation_jobs"], description="The kind of record changed"
    )
    entity_id: Annotated[EntityId | None, BeforeValidator(blank)] = Field(
        default=None, description="One record's history (use with entity_type)"
    )
    from_date: CalendarDate = Field(default=None, examples=["2026-12-01"], description="First day, India time")
    # checked after from_date, which must stay above it
    to_date: Annotated[CalendarDate, AfterValidator(period_rules.period_end)] = Field(
        default=None, examples=["2026-12-23"], description="Last day (included), India time"
    )
    limit: int = Field(default=15, ge=1, le=100)
    cursor: Cursor | None = None


class AuditActor(BaseModel):
    type: str = Field(description="PLATFORM_ADMIN, CUSTOMER_USER, CONSUMER or SYSTEM")
    id: UUID | None = Field(description="null for SYSTEM")
    name: str | None = Field(description="Admin or customer user's name; null for SYSTEM and CONSUMER")
    email: str | None


class AuditBrand(BaseModel):
    brand_id: UUID
    brand_code: str
    name: str


class AuditEntity(BaseModel):
    type: str = Field(description="The table of the record changed, e.g. code_generation_jobs")
    id: str | None = Field(description="Its key, as text")


class AuditLogItem(BaseModel):
    audit_id: int
    created_at: datetime
    action: str = Field(examples=["code_job.create"])
    actor: AuditActor
    brand: AuditBrand | None = Field(description="null for actions outside a company, such as a login")
    entity: AuditEntity
    old_values: dict[str, Any] | None = Field(description="Changed fields before; null when nothing was there")
    new_values: dict[str, Any] | None = Field(description="Changed fields after, or the action's details")
    ip_address: str | None
    request_id: str | None = Field(description="Matches the X-Request-ID of the request that did it")


class AuditLogListResponse(BaseModel):
    items: list[AuditLogItem]
    next_cursor: str | None  # pass it as `cursor` to get the next page; None on the last page
