"""Strict, streaming reader for the Phase 3 Lexicon JSONL format."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator


class LexiconFormatError(ValueError):
    """A Lexicon file contains a malformed or incompatible record."""


def _files(path: str | Path) -> list[Path]:
    source = Path(path)
    if source.is_file():
        return [source]
    if source.is_dir():
        return sorted(source.glob("*.jsonl"))
    raise FileNotFoundError(f"Lexicon not found: {source}")


def iter_lexicon_terms(path: str | Path) -> Iterator[tuple[str, int]]:
    """Yield normalized ``(term, df)`` records from a Lexicon file/directory."""
    files = _files(path)
    if not files:
        raise FileNotFoundError(f"No Lexicon JSONL files found: {path}")

    def records() -> Iterator[tuple[str, int]]:
        seen_terms: set[str] = set()
        expected_term_id = 1
        previous_term = None
        for file_path in files:
            try:
                with file_path.open("r", encoding="utf-8") as handle:
                    for line_number, line in enumerate(handle, start=1):
                        where = f"{file_path}:{line_number}"
                        try:
                            record = json.loads(line)
                        except (json.JSONDecodeError, UnicodeDecodeError) as error:
                            raise LexiconFormatError(f"{where}: invalid JSON/UTF-8") from error
                        if not isinstance(record, dict):
                            raise LexiconFormatError(f"{where}: record must be an object")
                        if set(record) != {"term_id", "term", "df"}:
                            raise LexiconFormatError(f"{where}: expected term_id, term, and df")
                        term_id, term, df = record["term_id"], record["term"], record["df"]
                        if (
                            isinstance(term_id, bool)
                            or not isinstance(term_id, int)
                            or term_id < 1
                        ):
                            raise LexiconFormatError(
                                f"{where}: term_id must be a positive integer"
                            )
                        if not isinstance(term, str) or not term or term != term.strip().lower():
                            raise LexiconFormatError(f"{where}: term must be a non-empty normalized string")
                        if term_id != expected_term_id:
                            raise LexiconFormatError(
                                f"{where}: term IDs must be contiguous and increasing; "
                                f"expected {expected_term_id}, got {term_id}"
                            )
                        if previous_term is not None and term <= previous_term:
                            raise LexiconFormatError(
                                f"{where}: terms must be in strict alphabetical order"
                            )
                        if isinstance(df, bool) or not isinstance(df, int) or df < 1:
                            raise LexiconFormatError(
                                f"{where}: df must be a positive integer"
                            )
                        if term in seen_terms:
                            raise LexiconFormatError(f"{where}: duplicate term")
                        seen_terms.add(term)
                        expected_term_id += 1
                        previous_term = term
                        yield term, df
            except UnicodeDecodeError as error:
                raise LexiconFormatError(f"{file_path}: invalid UTF-8") from error

    return records()
