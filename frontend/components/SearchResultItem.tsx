import { ArrowUp, CheckCircle2, Clock, Eye } from "lucide-react";
import { formatCount, formatDate } from "@/lib/format";
import { queryTerms } from "@/lib/search";
import type { SearchResult } from "@/types/search";

function Highlight({ text, query }: { text: string; query: string }) {
  const terms = queryTerms(query).filter((t) => t.length > 1).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!terms.length) return <>{text}</>;
  const re = new RegExp(`(\\b(?:${terms.join("|")})\\w*)`, "gi");
  return (
    <>
      {text.split(re).map((part, i) =>
        i % 2 === 1 ? <strong key={i} className="font-semibold text-primary">{part}</strong> : <span key={i}>{part}</span>,
      )}
    </>
  );
}

export default function SearchResultItem({ result, query }: { result: SearchResult; query: string }) {
  return (
    <article className="border-b border-border py-5 first:pt-0 last:border-b-0">
      <h2 className="text-title">
        {/* TODO(backend): link to the question detail page once it exists. */}
        <a href="#" onClick={(e) => e.preventDefault()} className="rounded-sm text-accent hover:text-accent-hover hover:underline">
          {result.title}
        </a>
      </h2>
      <p className="mt-1 line-clamp-2 text-body text-secondary"><Highlight text={result.excerpt} query={query} /></p>
      <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <ul className="flex flex-wrap gap-2" aria-label="Tags">
          {result.tags.map((t) => (
            <li key={t} className="rounded-sm bg-subtle px-2 py-0.5 font-mono text-caption text-secondary">{t}</li>
          ))}
        </ul>
        <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption text-secondary">
          {result.hasAcceptedAnswer && (
            <li className="flex items-center gap-1 text-accent"><CheckCircle2 aria-hidden="true" className="h-3.5 w-3.5" />Accepted</li>
          )}
          <li className="flex items-center gap-1"><ArrowUp aria-hidden="true" className="h-3.5 w-3.5" /><span className="sr-only">Votes: </span>{result.votes}</li>
          <li className="flex items-center gap-1"><Eye aria-hidden="true" className="h-3.5 w-3.5" />{formatCount(result.views)} views</li>
          <li className="flex items-center gap-1"><Clock aria-hidden="true" className="h-3.5 w-3.5" /><time dateTime={result.createdAt}>{formatDate(result.createdAt)}</time></li>
        </ul>
      </div>
    </article>
  );
}
