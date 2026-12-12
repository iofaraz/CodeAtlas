# CodeAtlas — Frontend (mock-data prototype)

Next.js 14 (App Router) + TypeScript + Tailwind CSS 3. Mock data only; no backend calls.

## Prerequisites
- Node.js **18.18+** (tested on Node 20), npm 9+

## Commands
```bash
npm install        # install dependencies
npm run dev        # dev server → http://localhost:3000
npm run typecheck  # tsc --noEmit
npm run lint       # next lint
npm run build      # production build
npm start          # serve the production build
```

## Structure
```
app/            layout.tsx (fonts, metadata), page.tsx, globals.css (design tokens)
components/     SearchApp (state owner) · LandingPage · SearchPage · Logo · SearchInput
                SearchSuggestions · SearchModeSelector · FilterDropdown
                SearchResultsList · SearchResultItem · EmptyState · Pagination
data/           mockQuestions.ts — 30 sample CS questions, suggestion phrases, example searches
lib/            search.ts (mock search service = API boundary) · format.ts
types/          search.ts — SearchQuestion, SearchResult, SearchFilters, SearchMode, SearchParams, SearchResponse
docs/           frontend-handoff.md
```

## Components
- **SearchApp** – holds query, mode, filters, sort, page; calls the service; shows Landing (no query yet) or Results.
- **SearchInput** – controlled combobox: clear button, Enter submit, autocomplete (↑/↓/Enter/Esc, click outside closes, arrow button copies a suggestion into the input).
- **FilterDropdown** – generic single/multi-select popover (fixed-positioned so it works inside the horizontally scrollable mobile filter row).
- **SearchResultItem** – title (blue), highlighted excerpt, tags (mono), Accepted / votes / views / date.

## Design tokens
Colors, radii in `app/globals.css` (`:root` CSS variables) → mapped in `tailwind.config.ts`. Type scale (display, heading, title, input, body, label, caption) and font families are in `tailwind.config.ts`. Fonts (Inter, JetBrains Mono) are bundled via `@fontsource-variable/*`, so no network is needed at build time.

## Mock search
`lib/search.ts` over `data/mockQuestions.ts`:
- **Keyword**: stop words removed, simple plural stemming, prefix matching; *all* terms must match (title weight 3, tags 2, excerpt 1).
- **Semantic** (a mock approximation, *not* real semantic search): ≥50% of terms must match; tolerates one-letter typos; small synonym map.
- Then tag filter (all selected tags), accepted filter, sort (relevance/votes/views/newest), pagination (6 per page).

## FastAPI integration — replace `lib/search.ts`
Keep these signatures; swap bodies for `fetch()` calls (e.g. `NEXT_PUBLIC_API_URL`):
| Function | Future endpoint (suggested) |
|---|---|
| `searchQuestions(params: SearchParams): Promise<SearchResponse>` | `GET /search?q=&mode=&tags=&accepted=&sort=&page=&page_size=` |
| `getSuggestions(prefix): Promise<string[]>` | `GET /suggest?q=` (Trie) |
| `getAllTags(): Promise<string[]>` | `GET /tags` |

Map backend JSON to `SearchResponse` inside the service; components don't change. `queryTerms` (used for excerpt highlighting) can stay client-side or be replaced by backend highlight data. Add CORS on FastAPI for the Next.js origin.

## Integrating into your existing repo
**Essential (copy):** `components/`, `data/`, `lib/`, `types/`, `app/page.tsx` (or render `<SearchApp />` from your page).
**Merge, don't overwrite:**
- `app/globals.css` — copy the `:root` variables and the `@layer base` block.
- `tailwind.config.ts` — merge the `theme.extend` block (colors, borderRadius, fontFamily, fontSize); update `content` globs to include `components/`.
- `app/layout.tsx` — add the two `@fontsource-variable` imports.
- `package.json` — add `lucide-react`, `@fontsource-variable/inter`, `@fontsource-variable/jetbrains-mono`.

**Likely to conflict:** `package.json`, `tsconfig.json` (needs the `@/*` → `./*` path alias; if your alias root is `src/`, move folders there), `next.config.mjs`, `postcss.config.mjs`, `.eslintrc.json`. Keep your own versions of these. Tailwind 4 projects: tokens must be ported to `@theme`; this project targets Tailwind 3.4.
