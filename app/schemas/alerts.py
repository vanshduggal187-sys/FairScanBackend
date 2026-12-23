from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AlertType = Literal[
    "DUPLICATE_SCAN",
    "REVOKED_CODE_SCAN",
    "GEO_ANOMALY",
    "HIGH_VELOCITY",
    "BRUTE_FORCE_INVALID",
    "RECALLED_BATCH_SCAN",
    "INVALID_CODE_SCAN",
]
AlertSeverity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
AlertStatus = Literal["OPEN", "ACKNOWLEDGED", "RESOLVED", "DISMISSED"]
# what an admin may set; DISMISSED stays readable for older alerts but is no longer set
SettableAlertStatus = Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"]


class AlertListQuery(BaseModel):
    """Filters for the admin panel's alert list. Leave a filter out to get every value."""

    status: AlertStatus | None = None
    alert_type: AlertType | None = None
    severity: AlertSeverity | None = None
    limit: int = Field(default=15, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=200, description="next_cursor of the previous page")


class AlertItem(BaseModel):
    alert_id: UUID
    alert_type: str
    severity: str
    status: str
    title: str
    details: dict[str, Any]
    brand_id: UUID | None  # NULL for invalid-code alerts: a made-up code belongs to no brand
    code_id: UUID | None
    scan_id: int | None
    created_at: datetime
    updated_at: datetime


class AlertListResponse(BaseModel):
    items: list[AlertItem]
    next_cursor: str | None  # pass it as `cursor` to get the next page; None on the last page


class AlertStatusChange(BaseModel):
    """PATCH /admin/alerts/{alert_id}. Any status may follow any other, so a resolved alert can be reopened."""

    model_config = ConfigDict(extra="forbid")

    status: SettableAlertStatus = Field(examples=["ACKNOWLEDGED"])
