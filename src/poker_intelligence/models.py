"""Canonical data models for poker intelligence.

This module currently defines the minimal record for a single player's
cash-game session result.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator

_DATE_FORMAT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class CashGamePlayerResult(BaseModel):
    """One player's net result for one cash-game session.

    A record represents that a specific player participated in a specific
    cash-game session and finished with the given net result.

    Missing participation is represented by the absence of a record, not by a
    zero ``net_result``. A ``net_result`` of ``Decimal("0")`` means the player
    participated and broke even.
    """

    model_config = ConfigDict(strict=False, frozen=True)

    player: str
    session_date: date
    net_result: Decimal

    @field_validator("player", mode="before")
    @classmethod
    def validate_player(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("player must be a string")
        if not value.strip():
            raise ValueError("player must not be empty or whitespace-only")
        return value

    @field_validator("session_date", mode="before")
    @classmethod
    def validate_session_date(cls, value: Any) -> date:
        # datetime is a subclass of date; reject it to keep the field date-only.
        if isinstance(value, datetime):
            raise ValueError("session_date must be a date, not a datetime")
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            if _DATE_FORMAT.fullmatch(value) is None:
                raise ValueError(f"session_date must use the exact YYYY-MM-DD format: {value!r}")
            try:
                return date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError(f"session_date is not a valid ISO date: {value!r}") from exc
        raise ValueError("session_date must be a date or an exact YYYY-MM-DD string")

    @field_validator("net_result", mode="before")
    @classmethod
    def validate_net_result(cls, value: Any) -> Decimal:
        # Reject bool explicitly (bool is a subclass of int).
        if isinstance(value, bool):
            raise ValueError("net_result must be a numeric decimal value, not bool")
        # Reject float to avoid binary floating-point money representation.
        if isinstance(value, float):
            raise ValueError("net_result must not be a float; use Decimal, int, or str")
        if isinstance(value, Decimal):
            result = value
        elif isinstance(value, int):
            result = Decimal(value)
        elif isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("net_result must not be an empty string")
            try:
                result = Decimal(stripped)
            except InvalidOperation as exc:
                raise ValueError(f"net_result is not a valid decimal: {value!r}") from exc
        else:
            raise ValueError("net_result must be a Decimal, int, or decimal string")
        if not result.is_finite():
            raise ValueError("net_result must be a finite decimal value")
        return result
