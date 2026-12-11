from datetime import date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from poker_intelligence.models import CashGamePlayerResult


def test_positive_result() -> None:
    record = CashGamePlayerResult(
        player="Player A",
        session_date=date(2024, 1, 5),
        net_result=Decimal("125.50"),
    )

    assert record.player == "Player A"
    assert record.session_date == date(2024, 1, 5)
    assert record.net_result == Decimal("125.50")


def test_negative_result() -> None:
    record = CashGamePlayerResult(
        player="Player B",
        session_date=date(2024, 1, 5),
        net_result=Decimal("-40"),
    )

    assert record.net_result == Decimal("-40")


def test_zero_result_represents_break_even_participation() -> None:
    """A zero result means the player participated and broke even.

    Missing participation is represented by the absence of a record, not by zero.
    """

    record = CashGamePlayerResult(
        player="Player C",
        session_date=date(2024, 2, 1),
        net_result=Decimal("0"),
    )

    assert record.net_result == Decimal("0")


@pytest.mark.parametrize("bad_player", ["", "   ", "\n\t"])
def test_invalid_or_empty_player_identifier(bad_player: str) -> None:
    with pytest.raises(ValidationError):
        CashGamePlayerResult(
            player=bad_player,
            session_date=date(2024, 1, 1),
            net_result=Decimal("10"),
        )


@pytest.mark.parametrize("bad_player", [None, 123, 12.5, [], {}, object()])
def test_invalid_player_types(bad_player: object) -> None:
    with pytest.raises(ValidationError):
        CashGamePlayerResult(
            player=bad_player,  # type: ignore[arg-type]
            session_date=date(2024, 1, 1),
            net_result=Decimal("10"),
        )


@pytest.mark.parametrize(
    "session_date",
    [date(2024, 1, 5), "2024-01-05"],
)
def test_session_date_accepts_date_and_exact_iso_string(session_date: date | str) -> None:
    record = CashGamePlayerResult(
        player="Player D",
        session_date=session_date,  # type: ignore[arg-type]
        net_result=Decimal("10"),
    )

    assert record.session_date == date(2024, 1, 5)


@pytest.mark.parametrize(
    "bad_session_date",
    [
        "2024-99-99",  # invalid calendar date
        "2024-1-5",  # not zero-padded
        "20240105",  # ISO basic format
        "2024-W01-5",  # ISO week date
        "2024-01-05T00:00:00",  # datetime string
        "2024/01/05",  # non-ISO separators
        " 2024-01-05 ",  # surrounding whitespace
        "24-01-05",  # two-digit year
    ],
)
def test_session_date_string_must_be_exact_yyyy_mm_dd(bad_session_date: str) -> None:
    with pytest.raises(ValidationError):
        CashGamePlayerResult(
            player="Player D",
            session_date=bad_session_date,  # type: ignore[arg-type]
            net_result=Decimal("10"),
        )


def test_datetime_session_date_is_rejected() -> None:
    with pytest.raises(ValidationError):
        CashGamePlayerResult(
            player="Player D",
            session_date=datetime(2024, 1, 5, 12, 0),
            net_result=Decimal("10"),
        )


@pytest.mark.parametrize("bad_session_date", [None, 123, 12.5, [], {}, object()])
def test_invalid_session_date_types(bad_session_date: object) -> None:
    with pytest.raises(ValidationError):
        CashGamePlayerResult(
            player="Player D",
            session_date=bad_session_date,  # type: ignore[arg-type]
            net_result=Decimal("10"),
        )


@pytest.mark.parametrize(
    "bad_value",
    [
        12.34,  # float is disallowed to avoid binary FP money issues
        True,  # bool is disallowed
        "abc",  # not a decimal
        "",  # empty string
        "   ",  # whitespace-only string
        object(),  # unsupported type
    ],
)
def test_invalid_financial_values(bad_value: object) -> None:
    with pytest.raises(ValidationError):
        CashGamePlayerResult(
            player="Player E",
            session_date=date(2024, 3, 10),
            net_result=bad_value,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "bad_value",
    [
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        "NaN",
        "Infinity",
        "-Infinity",
    ],
)
def test_non_finite_net_result_is_rejected(bad_value: object) -> None:
    with pytest.raises(ValidationError):
        CashGamePlayerResult(
            player="Player E",
            session_date=date(2024, 3, 10),
            net_result=bad_value,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"session_date": date(2024, 1, 1), "net_result": Decimal("1")},
        {"player": "Player F", "net_result": Decimal("1")},
        {"player": "Player F", "session_date": date(2024, 1, 1)},
        {},
    ],
)
def test_missing_required_fields(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        CashGamePlayerResult(**payload)  # type: ignore[arg-type]


def test_model_is_frozen_and_fields_cannot_be_reassigned() -> None:
    record = CashGamePlayerResult(
        player="Player G",
        session_date=date(2024, 4, 1),
        net_result=Decimal("25"),
    )

    with pytest.raises(ValidationError):
        record.player = "Player H"
    with pytest.raises(ValidationError):
        record.session_date = date(2024, 4, 2)
    with pytest.raises(ValidationError):
        record.net_result = Decimal("0")
