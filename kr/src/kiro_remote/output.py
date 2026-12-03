"""Shared progress output: notes go to stderr (or wherever progress_stream says) so stdout stays parseable."""

from __future__ import annotations

from .config import progress_stream


def say(message: str = "") -> None:
    print(message, file=progress_stream(), flush=True)
