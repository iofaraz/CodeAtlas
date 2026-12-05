# CodeAtlas

### Navigate the World of Technical Knowledge

CodeAtlas is a search engine for technical knowledge built
using concepts and algorithms from Data Structures and
Algorithms (DSA).

The project uses Stack Exchange data to provide efficient
searching, relevance-based ranking, autocomplete, and
semantic search.

## Project Objectives

- Implement a custom Lexicon.
- Implement Forward and Inverted Indexes.
- Implement Index Partitioning using Barrels.
- Develop efficient search and ranking algorithms.
- Implement Trie-based autocomplete.
- Explore semantic search.
- Support dynamic content addition.

## Technology Stack

| Component | Technology |
|---|---|
| Language | Python 3 |
| Backend | FastAPI |
| Frontend | Next.js |
| Frontend Language | TypeScript |
| Styling | Tailwind CSS |
| XML Processing | lxml |
| Text Processing | NLTK |
| Version Control | Git and GitHub |

## Dataset

Initial dataset: Computer Science Stack Exchange.

Source: https://archive.org/details/stackexchange

## Project Structure

- backend/ - Backend and search engine implementation
- frontend/ - Web application
- data/ - Raw and processed datasets
- indexes/ - Generated indexing structures
- scripts/ - Utility scripts
- tests/ - Testing
- docs/ - Project documentation

## Integration Tests

The search integration tests use the generated dataset and indexes and are
skipped unless explicitly enabled. With the backend runtime dependencies
installed, run these commands from the repository root in PowerShell:

```powershell
$python = "backend\.venv\Scripts\python.exe"
& $python -m pip install -r requirements-test.txt
$env:CODEATLAS_RUN_INTEGRATION = "1"
& $python -m pytest tests/integration/test_search_integration.py -v
```

Without `CODEATLAS_RUN_INTEGRATION=1`, ordinary test runs skip the integration
tests without loading the dataset or indexes.

## Academic Information

Course: CS-250 - Data Structures and Algorithms

University: NUST

Class: BESE-2025

Semester: Fall 2026

## Project Status

Currently in the initial project setup and planning stage.

## License

Dataset licensing and attribution will follow the
applicable Stack Exchange data dump license.
