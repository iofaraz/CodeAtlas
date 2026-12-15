# Dataset provenance and license

CodeAtlas processes question posts from Computer Science Stack Exchange's
`Posts.xml` data dump. The raw dump is user-provided at `data/raw/Posts.xml`
and is not redistributed by this repository. The processed corpus retains
post IDs, titles, bodies, tags, scores, view counts, dates, and accepted-answer
IDs.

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
attribution files with the local source data. The project records post IDs so
that a post can be traced to its source, but current search responses do not
include author attribution or a canonical post URL. This repository therefore
does not claim that its current public result presentation satisfies all
attribution obligations. Add and verify appropriate attribution before
redistributing the processed content or deploying a public corpus-backed
instance.

The local project report records 50,083 distinct questions and a median of 124
whitespace-separated words across title and body. The raw source dump is not
committed, so these figures describe the generated local artifacts rather than
a reproducible download pinned by this repository.
