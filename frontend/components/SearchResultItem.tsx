import { queryTerms } from "@/lib/search";
import type { SearchResult } from "@/types/search";

function Highlight({ text, query }: { text: string; query: string }) {
  const terms = queryTerms(query).filter((term) => term.length > 1).map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!terms.length) return <>{text}</>;
  const re = new RegExp(`(\\b(?:${terms.join("|")})\\w*)`, "gi");
  return <>{text.split(re).map((part, index) => index % 2 === 1
    ? <strong key={index} className="font-semibold text-primary">{part}</strong>
    : <span key={index}>{part}</span>)}</>;
}

export default function SearchResultItem({ result, query }: { result: SearchResult; query: string }) {
  return (
    <article className="border-b border-border py-5 first:pt-0 last:border-b-0">
      <h2 className="text-title text-accent">
        {result.sourceUrl ? <a className="hover:underline" href={result.sourceUrl} target="_blank" rel="noreferrer">{result.title}</a> : result.title}
      </h2>
      <p className="mt-1 whitespace-pre-line line-clamp-3 text-body text-secondary"><Highlight text={result.excerpt} query={query} /></p>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <ul className="flex flex-wrap gap-2" aria-label="Tags">
          {result.tags.map((tag) => <li key={tag} className="rounded-sm bg-subtle px-2 py-0.5 font-mono text-caption text-secondary">{tag}</li>)}
        </ul>
        <p className="text-caption text-tertiary">
          {result.authorDisplayName && (
            <>Asked by {result.authorProfileUrl
              ? <a className="underline" href={result.authorProfileUrl} target="_blank" rel="noreferrer">{result.authorDisplayName}</a>
              : result.authorDisplayName} · </>
          )}
          Score: {result.relevanceScore.toPrecision(4)}{result.source ? ` · ${result.source}` : ""} · ID {result.id}
        </p>
      </div>
    </article>
  );
}
