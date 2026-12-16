"""The /events request body: one feed event, validated strictly.

Strict mode means no type coercion: "3" is not a revision, true is not 1,
and 1.0 is not 1. Unknown fields (including any attempt to send a "company")
are rejected. Anything invalid gets a 4xx before the database is touched.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

MAX_BIGINT = 2**63 - 1  # revisions are stored as Postgres bigint
BUSINESS_FIELDS = ("supplier", "visibility", "excerpt")

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    event_id: Identifier
    document_id: Identifier
    revision: Annotated[int, Field(gt=0, le=MAX_BIGINT)]
    operation: Literal["upsert", "withdraw"]
    supplier: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None
    visibility: Literal["operations", "finance"] | None = None
    excerpt: Annotated[str, StringConstraints(max_length=100_000)] | None = None

    @field_validator("event_id", "document_id", "supplier")
    @classmethod
    def not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("event_id", "document_id", "supplier", "excerpt")
    @classmethod
    def no_nul_characters(cls, value: str | None) -> str | None:
        # Postgres text cannot store NUL; reject it here as a 4xx instead of a DB error.
        if value is not None and "\x00" in value:
            raise ValueError("must not contain NUL characters")
        return value

    @model_validator(mode="after")
    def fields_match_operation(self) -> "EventIn":
        if self.operation == "upsert":
            missing = [name for name in BUSINESS_FIELDS if getattr(self, name) is None]
            if missing:
                raise ValueError(f"upsert requires {', '.join(missing)}")
        else:
            # "Omit these three fields on withdraw": present-but-null counts as present.
            present = [name for name in BUSINESS_FIELDS if name in self.model_fields_set]
            if present:
                raise ValueError(f"withdraw must omit {', '.join(present)}")
        return self

    def payload(self) -> dict:
        """The event exactly as sent (only the fields the caller supplied)."""
        return self.model_dump(exclude_unset=True)

    def business_fields(self) -> dict:
        """What defines a revision's content: operation plus, for upserts, the three fields."""
        fields = {"operation": self.operation}
        if self.operation == "upsert":
            fields.update(supplier=self.supplier, visibility=self.visibility, excerpt=self.excerpt)
        return fields
