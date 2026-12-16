# Dataset provenance and licensing

## Source and archive

The processed question corpus comes from Computer Science Stack Exchange
(`cs.stackexchange.com`). The supplied archive was `cs.stackexchange.com.7z`,
downloaded on **November 15, 2026**, from the
[Internet Archive dump path](https://archive.org/download/stackexchange_20251231/stackexchange_20251231/cs.stackexchange.com.7z).
The path identifies the Stack Exchange dump dated **December 31, 2025**; this
is the archive's dump date, not its download date. The archive's supplied
`license.txt` and the generated audit report are separate evidence sources.

## License evidence

The downloaded archive included `license.txt`. It states that non-beta Stack
Exchange data dumps are licensed as a whole under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). It also says
some individual contributions may originally have been published under
[CC BY-SA 2.5](https://creativecommons.org/licenses/by-sa/2.5/),
[CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/), or
CC BY-SA 4.0. The dump-level license must not be read as evidence that every
individual contribution was originally made under version 4.0. Attribution is
required.

The supplied file specifies that republished content must:

- Visually identify the originating Stack Exchange site.
- Link directly to the original question.
- Display the author's name and link it directly to that author's profile.
- Use direct site links without obfuscated or redirected URLs.
- Keep links in standard HTML available with JavaScript disabled.
- Avoid the `nofollow` attribute.

## Dataset audit evidence

The supplied generated `dataset_report.txt` says it was generated on November
15, 2026. It reports 109,426 total posts, comprising 50,083 questions and
58,601 answers; 109,426 unique post IDs; 50,083 unique question IDs; and 672
distinct tags. It reports a median of 128 and average of 163.6 whitespace
words across question titles and bodies. Its question-field checks report
non-empty titles, bodies, scores, view counts, creation dates, and tags for all
50,083 questions. The audit lists `Badges.xml`, `Comments.xml`, `PostHistory.xml`,
`PostLinks.xml`, `Posts.xml`, `Tags.xml`, `Users.xml`, and `Votes.xml` in the
dataset directory.

These are statistics reported by the generated audit. The report does not
independently verify the archive's contents, archive date, or license; the
archive URL and supplied `license.txt` provide those separate provenance and
license records.

## Attribution implementation and remaining coverage

The results UI identifies Computer Science Stack Exchange. Question titles
link to the question URL, and results with an author profile URL link the
author's displayed name directly to that profile. These are ordinary HTML
anchors without `nofollow`. Search URLs are server-rendered from the API so
their result links are present in the initial HTML without client-side
JavaScript. The browser can also submit a search using the standard GET form.

The original Posts.xml `OwnerUserId` is sufficient to construct the site's
direct profile path (`https://cs.stackexchange.com/users/{OwnerUserId}`) when
it is a valid positive numeric ID. The preprocessing pipeline preserves that
direct profile URL and joins `Users.xml` by user ID to recover missing
`OwnerDisplayName` values. A read-only scan of supplied Posts.xml found numeric
owner IDs for 48,691 of 50,083 questions; 1,392 had no numeric owner ID. A
second scan found all 25,431 distinct numeric question-owner IDs represented
with a display name in Users.xml. The supplied XML therefore contains
sufficient ID/name data for questions with numeric owner IDs. A profile URL
cannot be constructed reliably for the 1,392 rows without numeric IDs. The current
processed JSONL contains no author names, profile URLs, or source URLs, and it
was deliberately not regenerated. Search supplies a canonical direct question
URL from each base document ID, but current results cannot display author names
or profile links. Full attribution compliance remains **pending** until the
corpus and dependent indexes are regenerated and rows without a reliable
author profile are handled or excluded from republication.

The data archive and generated indexes are local artifacts and are not
redistributed by this repository. To reproduce processing, extract the
archive's `Posts.xml` to `data/raw/Posts.xml` and run
`python scripts/preprocess_dataset.py`, then build the indexes using the
scripts under `scripts/`.
