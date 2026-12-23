"""A product's manufacturing batches (lots). Every QR label belongs to one batch; the batch's
expiry date is the labels' expiry."""

import re
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
)

from app.schemas.companies import Cursor
from app.schemas.text_rules import BlankAsMissing, StorableText

BatchStatus = Literal["ACTIVE", "RECALLED", "CLOSED"]


class BatchRules:
    """Cleans and checks the fields of a new batch; the messages are shown under the form's fields."""

    def __init__(self, *, first_year: int, last_year: int) -> None:
        self._date = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
        self._first_year = first_year
        self._last_year = last_year

    def number(self, value: str) -> str:
        """It is printed on packs and label sheets: no line breaks or invisible characters."""
        if not value.isprintable():
            raise ValueError("Use letters, digits, spaces and normal punctuation only.")
        return value

    def calendar_date(self, value: Any) -> date | None:
        """Only YYYY-MM-DD. A number or a date with a time is refused instead of guessed at; an empty
        date box means no date."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str) or not self._date.fullmatch(value.strip()):
            raise ValueError("Enter a date as YYYY-MM-DD.")
        try:
            day = date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError("This date does not exist. Check the day and month.") from None
        if not self._first_year <= day.year <= self._last_year:  # a half-typed year, e.g. 0026
            raise ValueError(f"The year must be between {self._first_year} and {self._last_year}.")
        return day

    def expiry(self, value: date | None, info: ValidationInfo) -> date | None:
        """Not before the manufacturing date. If that one is itself wrong, only its own error is shown."""
        made = info.data.get("manufacturing_date")
        if value is not None and made is not None and value < made:
            raise ValueError("Expiry can't be before the manufacturing date.")
        return value


rules = BatchRules(first_year=2000, last_year=2199)

CalendarDate = Annotated[date | None, BeforeValidator(rules.calendar_date)]


class BatchListQuery(BaseModel):
    """Filters for a product's batch list. Leave status out to get every batch."""

    model_config = ConfigDict(extra="forbid")

    status: BatchStatus | None = None
    limit: int = Field(default=15, ge=1, le=100)
    cursor: Cursor | None = None


class BatchCreateRequest(BaseModel):
    """A new batch always starts ACTIVE. Unknown fields are refused, so a status is never silently ignored."""

    model_config = ConfigDict(extra="forbid")

    batch_number: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100), AfterValidator(rules.number)
    ] = Field(examples=["SAF-2611-A"], description="The lot number on the pack. Unique for the product.")
    manufacturing_date: CalendarDate = Field(default=None, examples=["2026-11-01"])
    # checked after manufacturing_date, which must stay above it
    expiry_date: Annotated[CalendarDate, AfterValidator(rules.expiry)] = Field(
        default=None, examples=["2028-10-31"], description="Labels of this batch expire at the end of this day."
    )
    manufacturing_location: Annotated[
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=300), AfterValidator(StorableText())] | None,
        BeforeValidator(BlankAsMissing()),
    ] = Field(default=None, examples=["Pampore, J&K"])


class BatchItem(BaseModel):
    batch_id: UUID
    product_id: UUID
    batch_number: str
    manufacturing_date: date | None
    expiry_date: date | None
    manufacturing_location: str | None
    status: str
    recall_reason: str | None
    created_at: datetime


class BatchListResponse(BaseModel):
    items: list[BatchItem]
    next_cursor: str | None  # pass it as `cursor` to get the next page; None on the last page
