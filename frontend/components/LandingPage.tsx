import Logo from "./Logo";
import SearchInput from "./SearchInput";
import SearchModeSelector from "./SearchModeSelector";
import { EXAMPLE_SEARCHES } from "@/data/mockQuestions";
import type { SearchMode } from "@/types/search";

interface Props {
  input: string;
  onInputChange: (v: string) => void;
  onSubmit: (q: string) => void;
  mode: SearchMode;
  onModeChange: (m: SearchMode) => void;
}

export default function LandingPage({ input, onInputChange, onSubmit, mode, onModeChange }: Props) {
  return (
    <main className="flex min-h-screen flex-col items-center px-4 pt-[16vh] sm:pt-[22vh]">
      <h1 className="m-0">
        <Logo size="lg" />
        <span className="sr-only"> — Navigate the World of Technical Knowledge</span>
      </h1>
      <p className="mt-2 text-center text-input text-secondary">Navigate the World of Technical Knowledge.</p>
      <SearchInput className="mt-8 w-full max-w-[640px]" value={input} onChange={onInputChange} onSubmit={onSubmit} />
      <div className="mt-4"><SearchModeSelector value={mode} onChange={onModeChange} /></div>
      <div className="mt-6 flex max-w-[640px] flex-wrap items-center justify-center gap-x-5 gap-y-2 text-body">
        <span className="text-tertiary">Try</span>
        {EXAMPLE_SEARCHES.map((s) => (
          <button key={s} type="button" onClick={() => onSubmit(s)} className="rounded-sm text-accent hover:text-accent-hover hover:underline">
            {s}
          </button>
        ))}
      </div>
    </main>
  );
}
