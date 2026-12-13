from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.parquet_store import (
    CASH_GAME_RESULTS_SCHEMA,
    CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION,
    CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE,
    ParquetStorageError,
    read_cash_game_results_parquet,
    write_cash_game_results_parquet,
)


def _write_synthetic_parquet(path: Path, query: str) -> None:
    with duckdb.connect(":memory:") as connection:
        connection.execute(f"COPY ({query}) TO ? (FORMAT PARQUET)", [str(path)])


def _sample_records() -> list[CashGamePlayerResult]:
    return [
        CashGamePlayerResult(
            player="Player B",
            session_date=date(2025, 6, 21),
            net_result=Decimal("-10.00"),
        ),
        CashGamePlayerResult(
            player="Player A",
            session_date=date(2025, 6, 20),
            net_result=Decimal("125.50"),
        ),
        CashGamePlayerResult(
            player="Player C",
            session_date=date(2025, 6, 20),
            net_result=Decimal("0"),
        ),
    ]


def test_write_and_read_cash_game_results_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "runs" / "run_id=1" / "cash_game_results.parquet"

    written = write_cash_game_results_parquet(_sample_records(), path)
    records = read_cash_game_results_parquet(written)

    assert written == path
    assert records == [
        CashGamePlayerResult(
            player="Player A",
            session_date=date(2025, 6, 20),
            net_result=Decimal("125.50"),
        ),
        CashGamePlayerResult(
            player="Player C",
            session_date=date(2025, 6, 20),
            net_result=Decimal("0"),
        ),
        CashGamePlayerResult(
            player="Player B",
            session_date=date(2025, 6, 21),
            net_result=Decimal("-10.00"),
        ),
    ]


def test_successful_promotion_removes_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / "cash_game_results.parquet"

    write_cash_game_results_parquet(_sample_records(), path)

    assert path.is_file()
    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]


def test_empty_record_list_write_and_read_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "cash_game_results.parquet"

    write_cash_game_results_parquet([], path)

    assert read_cash_game_results_parquet(path) == []


def test_parquet_schema_is_explicit_and_correct(tmp_path: Path) -> None:
    path = tmp_path / "cash_game_results.parquet"
    write_cash_game_results_parquet(_sample_records(), path)

    with duckdb.connect(":memory:") as connection:
        schema = connection.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)",
            [str(path)],
        ).fetchall()
        row = connection.execute(
            "SELECT player, session_date, net_result, currency FROM read_parquet(?) ORDER BY player LIMIT 1",
            [str(path)],
        ).fetchone()

    assert [(row[0], row[1]) for row in schema] == [
        (column.name, column.duckdb_type) for column in CASH_GAME_RESULTS_SCHEMA
    ]
    assert row is not None
    assert row[0] == "Player A"
    assert row[1] == date(2025, 6, 20)
    assert row[2] == Decimal("125.50")
    assert row[3] == "CAD"
    assert isinstance(row[2], Decimal)


def test_decimal_values_survive_round_trip_exactly(tmp_path: Path) -> None:
    max_integer_digits = (
        CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION - CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE
    )
    exact_value = Decimal("9" * max_integer_digits + "." + "123456789012345678")
    path = tmp_path / "cash_game_results.parquet"

    write_cash_game_results_parquet(
        [
            CashGamePlayerResult(
                player="Player A",
                session_date=date(2025, 1, 1),
                net_result=exact_value,
            )
        ],
        path,
    )
    [record] = read_cash_game_results_parquet(path)

    assert record.net_result == exact_value
    assert isinstance(record.net_result, Decimal)


@pytest.mark.parametrize(
    "value",
    [
        Decimal("1." + ("1" * (CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE + 1))),
        Decimal(
            "1"
            * (
                CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION
                - CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE
                + 1
            )
        ),
    ],
)
def test_unsupported_decimal_precision_or_scale_is_rejected(tmp_path: Path, value: Decimal) -> None:
    path = tmp_path / "cash_game_results.parquet"

    with pytest.raises(ParquetStorageError):
        write_cash_game_results_parquet(
            [
                CashGamePlayerResult(
                    player="Player A",
                    session_date=date(2025, 1, 1),
                    net_result=Decimal("1.00"),
                ).model_copy(update={"net_result": value}, deep=False)
            ],
            path,
        )

    assert not path.exists()


@pytest.mark.parametrize(
    "value",
    [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")],
    ids=["nan", "infinity", "negative_infinity"],
)
def test_non_finite_decimal_is_rejected_at_storage_boundary(tmp_path: Path, value: Decimal) -> None:
    path = tmp_path / "cash_game_results.parquet"
    record = CashGamePlayerResult(
        player="Player A",
        session_date=date(2025, 1, 1),
        net_result=Decimal("1.00"),
    ).model_copy(update={"net_result": value}, deep=False)

    with pytest.raises(ParquetStorageError, match="finite Decimal"):
        write_cash_game_results_parquet([record], path)

    assert not path.exists()


def test_existing_immutable_snapshot_is_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "cash_game_results.parquet"
    original = [
        CashGamePlayerResult(
            player="Player A",
            session_date=date(2025, 1, 1),
            net_result=Decimal("10.00"),
        )
    ]
    replacement = [
        CashGamePlayerResult(
            player="Player B",
            session_date=date(2025, 1, 2),
            net_result=Decimal("20.00"),
        )
    ]
    write_cash_game_results_parquet(original, path)

    with pytest.raises(FileExistsError):
        write_cash_game_results_parquet(replacement, path)

    assert read_cash_game_results_parquet(path) == original
    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]


def test_failed_link_does_not_fall_back_to_replace_and_cleans_up_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cash_game_results.parquet"

    def fail_link(src: str | Path, dst: str | Path) -> None:
        raise OSError("simulated link failure")

    def unexpected_replace(src: str | Path, dst: str | Path) -> None:
        raise AssertionError("os.replace must not be used")

    monkeypatch.setattr("poker_intelligence.storage.parquet_store.os.link", fail_link)
    monkeypatch.setattr("poker_intelligence.storage.parquet_store.os.replace", unexpected_replace)

    with pytest.raises(OSError, match="simulated link failure"):
        write_cash_game_results_parquet(_sample_records(), path)

    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_read_rejects_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "does_not_exist.parquet"

    with pytest.raises(FileNotFoundError, match="does not exist"):
        read_cash_game_results_parquet(path)


@pytest.mark.parametrize(
    "query",
    [
        pytest.param(
            """
            SELECT 'Player A'::VARCHAR AS player,
                   DATE '2025-01-01' AS session_date,
                   1.00::DECIMAL(38,18) AS net_result
            """,
            id="missing_column",
        ),
        pytest.param(
            """
            SELECT 'Player A'::VARCHAR AS player,
                   DATE '2025-01-01' AS session_date,
                   1.00::DECIMAL(38,18) AS net_result,
                   'CAD'::VARCHAR AS currency,
                   'extra'::VARCHAR AS extra
            """,
            id="extra_column",
        ),
    ],
)
def test_read_rejects_missing_or_extra_columns(tmp_path: Path, query: str) -> None:
    path = tmp_path / "bad_columns.parquet"
    _write_synthetic_parquet(path, query)

    with pytest.raises(ParquetStorageError, match="schema columns"):
        read_cash_game_results_parquet(path)


@pytest.mark.parametrize(
    "query",
    [
        pytest.param(
            """
            SELECT 1::INTEGER AS player,
                   DATE '2025-01-01' AS session_date,
                   1.00::DECIMAL(38,18) AS net_result,
                   'CAD'::VARCHAR AS currency
            """,
            id="player_type",
        ),
        pytest.param(
            """
            SELECT 'Player A'::VARCHAR AS player,
                   DATE '2025-01-01' AS session_date,
                   1.00::DOUBLE AS net_result,
                   'CAD'::VARCHAR AS currency
            """,
            id="net_result_type",
        ),
        pytest.param(
            """
            SELECT 'Player A'::VARCHAR AS player,
                   '2025-01-01'::VARCHAR AS session_date,
                   1.00::DECIMAL(38,18) AS net_result,
                   'CAD'::VARCHAR AS currency
            """,
            id="session_date_type",
        ),
        pytest.param(
            """
            SELECT 'Player A'::VARCHAR AS player,
                   DATE '2025-01-01' AS session_date,
                   1.00::DECIMAL(38,18) AS net_result,
                   1::INTEGER AS currency
            """,
            id="currency_type",
        ),
    ],
)
def test_read_rejects_incorrect_column_types(tmp_path: Path, query: str) -> None:
    path = tmp_path / "bad_types.parquet"
    _write_synthetic_parquet(path, query)

    with pytest.raises(ParquetStorageError, match="unexpected type"):
        read_cash_game_results_parquet(path)


@pytest.mark.parametrize(
    ("query", "expected_message"),
    [
        pytest.param(
            """
            SELECT NULL::VARCHAR AS player,
                   DATE '2025-01-01' AS session_date,
                   1.00::DECIMAL(38,18) AS net_result,
                   'CAD'::VARCHAR AS currency
            """,
            "player",
            id="player",
        ),
        pytest.param(
            """
            SELECT 'Player A'::VARCHAR AS player,
                   NULL::DATE AS session_date,
                   1.00::DECIMAL(38,18) AS net_result,
                   'CAD'::VARCHAR AS currency
            """,
            "session_date",
            id="session_date",
        ),
        pytest.param(
            """
            SELECT 'Player A'::VARCHAR AS player,
                   DATE '2025-01-01' AS session_date,
                   NULL::DECIMAL(38,18) AS net_result,
                   'CAD'::VARCHAR AS currency
            """,
            "net_result",
            id="net_result",
        ),
        pytest.param(
            """
            SELECT 'Player A'::VARCHAR AS player,
                   DATE '2025-01-01' AS session_date,
                   1.00::DECIMAL(38,18) AS net_result,
                   NULL::VARCHAR AS currency
            """,
            "currency",
            id="currency",
        ),
    ],
)
def test_read_rejects_null_required_values(
    tmp_path: Path, query: str, expected_message: str
) -> None:
    path = tmp_path / "null_values.parquet"
    _write_synthetic_parquet(path, query)

    with pytest.raises(ParquetStorageError, match=expected_message):
        read_cash_game_results_parquet(path)


def test_read_rejects_unexpected_currency(tmp_path: Path) -> None:
    path = tmp_path / "bad_currency.parquet"
    _write_synthetic_parquet(
        path,
        """
        SELECT 'Player A'::VARCHAR AS player,
               DATE '2025-01-01' AS session_date,
               1.00::DECIMAL(38,18) AS net_result,
               'USD'::VARCHAR AS currency
        """,
    )

    with pytest.raises(ParquetStorageError, match="currency"):
        read_cash_game_results_parquet(path)


def test_read_validation_error_suppresses_cause_and_private_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private_value = "PRIVATE-MONEY-VALUE"
    path = tmp_path / "cash_game_results.parquet"
    _write_synthetic_parquet(
        path,
        """
        SELECT 'Player A'::VARCHAR AS player,
               DATE '2025-01-01' AS session_date,
               1.00::DECIMAL(38,18) AS net_result,
               'CAD'::VARCHAR AS currency
        """,
    )

    def reject_with_private_value(**_: object) -> CashGamePlayerResult:
        return CashGamePlayerResult(
            player="Player A",
            session_date=date(2025, 1, 1),
            net_result=private_value,  # type: ignore[arg-type]
        )

    monkeypatch.setattr(
        "poker_intelligence.storage.parquet_store.CashGamePlayerResult",
        reject_with_private_value,
    )

    with pytest.raises(ParquetStorageError) as exc_info:
        read_cash_game_results_parquet(path)

    message = str(exc_info.value)
    assert "record 0" in message
    assert "net_result" in message
    assert "value_error" in message
    assert private_value not in message
    assert exc_info.value.__cause__ is None


def test_duplicate_player_session_pair_is_rejected_before_temp_file_creation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cash_game_results.parquet"
    duplicate = CashGamePlayerResult(
        player="Player A",
        session_date=date(2025, 6, 20),
        net_result=Decimal("10.00"),
    )
    records = [duplicate, duplicate.model_copy(update={"net_result": Decimal("20.00")})]

    with pytest.raises(ParquetStorageError, match="duplicate \\(player, session_date\\) pair"):
        write_cash_game_results_parquet(records, path)

    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_duplicate_pair_error_does_not_echo_private_values(tmp_path: Path) -> None:
    path = tmp_path / "cash_game_results.parquet"
    private_player = "PRIVATE-PLAYER-NAME"
    duplicate = CashGamePlayerResult(
        player=private_player,
        session_date=date(2025, 6, 20),
        net_result=Decimal("1234.56"),
    )

    with pytest.raises(ParquetStorageError) as exc_info:
        write_cash_game_results_parquet([duplicate, duplicate], path)

    message = str(exc_info.value)
    assert private_player not in message
    assert "1234.56" not in message
    assert exc_info.value.__cause__ is None
