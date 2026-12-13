"""Parquet persistence for canonical cash-game result records.

Parquet is the canonical persisted representation of normalized cash-game facts.
This module writes and reads run-specific immutable snapshots. It does not manage
catalog metadata, current-snapshot selection, or ingestion orchestration.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
from pydantic import ValidationError

from poker_intelligence.models import CashGamePlayerResult
from poker_intelligence.storage.paths import DEFAULT_CURRENCY

CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION = 38
CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE = 18
_DECIMAL_TYPE = (
    f"DECIMAL({CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION},"
    f"{CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE})"
)


@dataclass(frozen=True, slots=True)
class CashGameResultColumn:
    """Schema definition for a persisted cash-game result column."""

    name: str
    duckdb_type: str
    nullable: bool


CASH_GAME_RESULTS_SCHEMA: tuple[CashGameResultColumn, ...] = (
    CashGameResultColumn("player", "VARCHAR", False),
    CashGameResultColumn("session_date", "DATE", False),
    CashGameResultColumn("net_result", _DECIMAL_TYPE, False),
    CashGameResultColumn("currency", "VARCHAR", False),
)


class ParquetStorageError(ValueError):
    """Raised when records cannot be safely persisted to or read from Parquet."""


def _column_names() -> list[str]:
    return [column.name for column in CASH_GAME_RESULTS_SCHEMA]


def _select_casted_columns() -> str:
    return ", ".join(
        f'CAST("{column.name}" AS {column.duckdb_type}) AS "{column.name}"'
        for column in CASH_GAME_RESULTS_SCHEMA
    )


def _validate_decimal_storage(value: Decimal, *, index: int) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ParquetStorageError(f"record {index}: net_result must be a finite Decimal")

    # Decimal tuples expose exponent/sign/digits without string rounding.
    _sign, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):
        # Should be unreachable because finite values were checked above.
        raise ParquetStorageError(f"record {index}: net_result must be a finite Decimal")

    scale = -exponent if exponent < 0 else 0
    if scale > CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE:
        raise ParquetStorageError(
            f"record {index}: net_result scale {scale} exceeds supported scale "
            f"{CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE}"
        )

    coefficient_digits = len(digits) if digits else 1
    integer_digits = (
        max(coefficient_digits - scale, 1) if exponent < 0 else coefficient_digits + exponent
    )
    precision = integer_digits + scale
    max_precision = CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION
    if precision > max_precision:
        raise ParquetStorageError(
            f"record {index}: net_result precision {precision} exceeds supported precision "
            f"{max_precision}"
        )

    # Guard the integer-width limit for DECIMAL(precision, scale).
    max_integer_digits = (
        CASH_GAME_RESULTS_STORAGE_DECIMAL_PRECISION - CASH_GAME_RESULTS_STORAGE_DECIMAL_SCALE
    )
    if integer_digits > max_integer_digits:
        raise ParquetStorageError(
            f"record {index}: net_result integer digits {integer_digits} exceed supported "
            f"{max_integer_digits}"
        )


def _normalize_record(
    record: CashGamePlayerResult, *, index: int
) -> tuple[str, object, Decimal, str]:
    if not isinstance(record, CashGamePlayerResult):
        raise ParquetStorageError(
            f"record {index}: expected CashGamePlayerResult, got {type(record).__name__}"
        )

    _validate_decimal_storage(record.net_result, index=index)
    return (record.player, record.session_date, record.net_result, DEFAULT_CURRENCY)


def _rows_from_records(
    records: list[CashGamePlayerResult],
) -> list[tuple[str, object, Decimal, str]]:
    rows: list[tuple[str, object, Decimal, str]] = []
    first_index_by_pair: dict[tuple[str, object], int] = {}
    for index, record in enumerate(records):
        row = _normalize_record(record, index=index)
        pair = (row[0], row[1])
        first_index = first_index_by_pair.get(pair)
        if first_index is not None:
            # Do not include player identifiers or monetary values: they may be
            # private. Record positions are sufficient for diagnosis.
            raise ParquetStorageError(
                f"record {index}: duplicate (player, session_date) pair; "
                f"first occurrence at record {first_index}"
            )
        first_index_by_pair[pair] = index
        rows.append(row)
    return rows


def write_cash_game_results_parquet(
    records: list[CashGamePlayerResult],
    path: str | Path,
) -> Path:
    """Write canonical cash-game records to a Parquet file.

    The write is atomic and no-clobber: records are written to a temporary file
    in the target directory and then promoted by atomically hard-linking that
    file into place. If the target already exists, promotion fails without
    overwriting it. There is deliberately no fallback to ``os.replace()``.
    """

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = _rows_from_records(records)
    columns = _column_names()
    placeholders = ", ".join(["?"] * len(columns))
    select_casted = _select_casted_columns()
    create_columns = ", ".join(f'"{c.name}" {c.duckdb_type}' for c in CASH_GAME_RESULTS_SCHEMA)

    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.tmp-",
            suffix=".parquet",
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)

        with duckdb.connect(":memory:") as connection:
            connection.execute(f"CREATE TABLE cash_game_results ({create_columns})")
            if rows:
                connection.executemany(
                    f"INSERT INTO cash_game_results ({', '.join(columns)}) VALUES ({placeholders})",
                    rows,
                )
            # Re-cast on write so the Parquet schema is explicit and stable.
            connection.execute(
                f"""
                COPY (
                    SELECT {select_casted}
                    FROM cash_game_results
                ) TO ? (FORMAT PARQUET)
                """,
                [str(temp_path)],
            )

        try:
            os.link(temp_path, target)
        except FileExistsError:
            raise FileExistsError(f"Parquet dataset already exists: {target}") from None
        return target
    finally:
        if temp_path is not None:
            # The target is promoted by a hard link, so the temporary name is
            # always removed once this call finishes (success or failure).
            temp_path.unlink(missing_ok=True)


def _describe_validation_error(exc: ValidationError) -> tuple[str, str]:
    # Exclude inputs and URLs so no raw cell values can leak into messages.
    errors = exc.errors(include_url=False, include_input=False)
    if not errors:
        return "record", "invalid value"

    first_error = errors[0]
    location = ".".join(str(part) for part in first_error["loc"])
    return location or "record", str(first_error["type"])


def _validate_schema(actual: list[tuple[Any, ...]]) -> None:
    # DESCRIBE returns: column_name, column_type, null, key, default, extra.
    # DuckDB does not preserve NOT NULL metadata when describing Parquet files,
    # so nullability is enforced by data validation on read. In particular, a
    # null value in any required column is rejected even though the Parquet
    # schema itself may report the column as nullable.
    expected_names = [column.name for column in CASH_GAME_RESULTS_SCHEMA]
    actual_names = [str(row[0]) for row in actual]
    if actual_names != expected_names:
        raise ParquetStorageError(
            f"unexpected Parquet schema columns: expected {expected_names}, got {actual_names}"
        )

    for column, row in zip(CASH_GAME_RESULTS_SCHEMA, actual, strict=True):
        actual_name = str(row[0])
        actual_type = str(row[1]).upper()
        expected_type = column.duckdb_type.upper()
        if actual_name != column.name:
            raise ParquetStorageError(
                f"unexpected Parquet schema column: expected {column.name}, got {actual_name}"
            )
        if actual_type != expected_type:
            raise ParquetStorageError(
                f"unexpected type for {column.name}: expected {expected_type}, got {actual_type}"
            )


def read_cash_game_results_parquet(path: str | Path) -> list[CashGamePlayerResult]:
    """Read canonical cash-game records from a Parquet file.

    The file must match the expected explicit schema. Returned rows are validated
    against ``CashGamePlayerResult`` before being returned.
    """

    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"Parquet dataset does not exist: {source}")

    with duckdb.connect(":memory:") as connection:
        schema_rows = connection.execute(
            "DESCRIBE SELECT * FROM read_parquet(?, hive_partitioning=false)",
            [str(source)],
        ).fetchall()
        if not schema_rows:
            raise ParquetStorageError("Parquet dataset has no columns")
        _validate_schema(schema_rows)

        rows = connection.execute(
            """
            SELECT player, session_date, net_result, currency
            FROM read_parquet(?, hive_partitioning=false)
            ORDER BY session_date, player
            """,
            [str(source)],
        ).fetchall()

    records: list[CashGamePlayerResult] = []
    for index, (player, session_date, net_result, currency) in enumerate(rows):
        if currency != DEFAULT_CURRENCY:
            raise ParquetStorageError(f"record {index}: currency must be {DEFAULT_CURRENCY!r}")
        if not isinstance(net_result, Decimal):
            raise ParquetStorageError(
                f"record {index}: net_result must be Decimal, got {type(net_result).__name__}"
            )
        _validate_decimal_storage(net_result, index=index)
        try:
            record = CashGamePlayerResult(
                player=player,
                session_date=session_date,
                net_result=net_result,
            )
        except ValidationError as exc:
            field_name, reason = _describe_validation_error(exc)
            # Suppress the Pydantic cause: its error payload contains the
            # original input values, which may include private player names or
            # monetary amounts.
            raise ParquetStorageError(f"record {index}: invalid {field_name} ({reason})") from None
        records.append(record)
    return records
