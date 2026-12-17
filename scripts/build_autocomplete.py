"""Build (and persist) the autocomplete Trie from the existing Lexicon.

Usage:
    python scripts/build_autocomplete.py --lexicon indexes/lexicon \
        --output indexes/autocomplete/trie.jsonl

The Lexicon is only read, never modified.
"""

import argparse
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from search_engine.autocomplete.lexicon_reader import iter_lexicon_terms  # noqa: E402
from search_engine.autocomplete.trie import Trie  # noqa: E402
from search_engine.autocomplete.trie_storage import save_trie  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lexicon", required=True, help="Lexicon JSONL file or directory")
    parser.add_argument("--output", required=True, help="Where to write the Trie file")
    args = parser.parse_args()

    start = time.perf_counter()
    trie = Trie()
    for term, df in iter_lexicon_terms(args.lexicon):
        trie.insert(term, df)
    built = time.perf_counter()
    written = save_trie(trie, args.output)
    done = time.perf_counter()

    print("terms inserted : %d" % len(trie))
    print("terms written  : %d -> %s" % (written, args.output))
    print("build time     : %.2fs, save time: %.2fs" % (built - start, done - built))
    return 0


if __name__ == "__main__":
    sys.exit(main())
