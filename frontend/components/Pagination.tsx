interface Props { page: number; totalPages: number; onPageChange: (page: number) => void }

const btn = "rounded-md border border-border-strong bg-page px-3 py-1.5 text-label text-primary hover:bg-subtle disabled:cursor-not-allowed disabled:border-border disabled:text-tertiary disabled:hover:bg-page";

export default function Pagination({ page, totalPages, onPageChange }: Props) {
  return (
    <nav aria-label="Pagination" className="mt-8 flex items-center gap-3">
      <button type="button" className={btn} disabled={page <= 1} onClick={() => onPageChange(page - 1)}>Previous page</button>
      <span className="text-caption text-secondary" aria-live="polite">Page {page} of {totalPages}</span>
      <button type="button" className={btn} disabled={page >= totalPages} onClick={() => onPageChange(page + 1)}>Next page</button>
    </nav>
  );
}
