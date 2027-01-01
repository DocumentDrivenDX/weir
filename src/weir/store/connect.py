"""Open one connection per command from ``WEIR_DATABASE_URL``."""

from __future__ import annotations

import os

import psycopg
from psycopg.rows import TupleRow

ENV_VAR = "WEIR_DATABASE_URL"


class StoreError(RuntimeError):
    """The store cannot be used; the message never holds the connection string."""


def connect(url: str | None = None) -> psycopg.Connection[TupleRow]:
    """Connect to the store named by ``url`` or ``WEIR_DATABASE_URL``.

    The URL is never printed. A failure reports the driver's message, which
    libpq writes without the password.
    """
    target = url if url is not None else os.environ.get(ENV_VAR)
    if not target:
        raise StoreError(f"set {ENV_VAR} to the store's connection string")
    try:
        return psycopg.connect(target)
    except psycopg.ProgrammingError:
        # A malformed string: the driver's message can quote part of it.
        raise StoreError(f"{ENV_VAR} is not a valid connection string") from None
    except psycopg.Error as exc:
        raise StoreError(f"cannot connect to the store: {first_line(exc)}") from None


def first_line(exc: Exception) -> str:
    """The first line of a driver error, which libpq writes without the password."""
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__
