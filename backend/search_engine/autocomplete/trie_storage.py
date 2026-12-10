"""Validated, atomic JSONL persistence for autocomplete Tries."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .trie import Trie

FORMAT_NAME = "codeatlas-autocomplete-trie"
FORMAT_VERSION = 1


class TrieFormatError(ValueError):
    """A persisted Trie has an invalid format or record."""


class TrieWriteError(OSError):
    """A Trie could not be written safely."""


def save_trie(trie: Trie, path: str | Path) -> int:
    if not isinstance(trie, Trie):
        raise TypeError("trie must be a Trie")
    target = Path(path)
    temporary = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({
                "format": FORMAT_NAME,
                "format_version": FORMAT_VERSION,
                "term_count": len(trie),
            }) + "\n")
            for term, df in trie.iter_terms():
                handle.write(json.dumps([term, df], ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        return len(trie)
    except OSError as error:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise TrieWriteError(f"could not write Trie to {target}") from error


def load_trie(path: str | Path, cache_size: int = 10) -> Trie:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(source)
    trie = Trie(cache_size=cache_size)
    try:
        with source.open("r", encoding="utf-8") as handle:
            first = handle.readline()
            header = json.loads(first)
            if (
                not isinstance(header, dict)
                or set(header) != {"format", "format_version", "term_count"}
                or header.get("format") != FORMAT_NAME
            ):
                raise TrieFormatError("invalid Trie header")
            version = header.get("format_version")
            if (
                isinstance(version, bool)
                or not isinstance(version, int)
                or version != FORMAT_VERSION
            ):
                raise TrieFormatError("unsupported Trie format version")
            count = header.get("term_count")
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise TrieFormatError("invalid Trie term_count")
            previous = None
            actual = 0
            for line_number, line in enumerate(handle, start=2):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as error:
                    raise TrieFormatError(f"invalid JSON on line {line_number}") from error
                if not isinstance(row, list) or len(row) != 2:
                    raise TrieFormatError(f"invalid term record on line {line_number}")
                term, df = row
                if not isinstance(term, str) or not term:
                    raise TrieFormatError(f"invalid term on line {line_number}")
                if isinstance(df, bool) or not isinstance(df, int) or df < 0:
                    raise TrieFormatError(f"invalid df on line {line_number}")
                if previous is not None and term <= previous:
                    raise TrieFormatError("Trie terms must be unique and strictly ordered")
                trie.insert(term, df)
                previous = term
                actual += 1
            if actual != count:
                raise TrieFormatError(f"expected {count} terms, found {actual}")
    except UnicodeDecodeError as error:
        raise TrieFormatError("Trie file is not valid UTF-8") from error
    except json.JSONDecodeError as error:
        raise TrieFormatError("invalid Trie JSON") from error
    return trie
