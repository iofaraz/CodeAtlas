# Dataset provenance and license

CodeAtlas processes question posts from Computer Science Stack Exchange's
`Posts.xml` data dump. The raw dump is user-provided at `data/raw/Posts.xml`
and is not redistributed by this repository. The processed corpus retains
post IDs, titles, bodies, tags, scores, view counts, dates, accepted-answer
IDs, the source `Link` when present, and the source `OwnerDisplayName` when
present. Search APIs expose these as `source_url` and `author_display_name`;
records without source metadata render without invented attribution.

Stack Exchange states that publicly accessible user contributions use
Creative Commons Attribution-ShareAlike licenses, with the license applying
to a contribution depending on its revision date: CC BY-SA 2.5 before
2011-04-08, CC BY-SA 3.0 from 2011-04-08 through 2018-05-01, and CC BY-SA 4.0
on or after 2018-05-02. Stack Exchange describes the Creative Commons Data
Dump as licensed under CC BY-SA. See the [Stack Overflow licensing
statement](https://stackoverflow.com/help/licensing) and the
[Public Network Terms of Service](https://stackoverflow.com/legal/terms-of-service/public).

The exact dump release and its accompanying license/attribution file are not
stored in this repository, so the license for a particular local corpus must
be checked against the downloaded release. Keep that release's license and
attribution files with the local source data. Because the release used for the
current local corpus cannot be recovered from this checkout, its date and exact
license notice remain unverified. Do not redistribute the corpus until those
files and the release identity have been recorded.

To reproduce the processed corpus, obtain the Computer Science Stack Exchange
`Posts.xml` release, place it at `data/raw/Posts.xml`, and run
`python scripts/preprocess_dataset.py`; then build the lexicon, indexes,
barrels, and LSA artifacts with the scripts in `scripts/`. Processing keeps
`PostTypeId=1` records, cleans HTML, parses tags, tokenizes title/body text,
and skips invalid or empty questions. Raw dumps and generated indexes are not
committed.

The local project report records 50,083 distinct questions and a median of 124
whitespace-separated words across title and body. The raw source dump is not
committed, so these figures describe the generated local artifacts rather than
a reproducible download pinned by this repository.
