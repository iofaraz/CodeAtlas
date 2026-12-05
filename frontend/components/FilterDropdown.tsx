"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";

export interface FilterOption { value: string; label: string }

interface Props {
  label: string;
  options: FilterOption[];
  value: string[];
  onChange: (value: string[]) => void;
  multiple?: boolean;
  /** Highlights the control as an active (non-default) selection. */
  active?: boolean;
}

export default function FilterDropdown({ label, options, value, onChange, multiple = false, active = false }: Props) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState({ left: 0, top: 0 });
  const btnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const toggle = () => {
    if (!open && btnRef.current) {
      const r = btnRef.current.getBoundingClientRect();
      setPos({ left: Math.max(8, Math.min(r.left, window.innerWidth - 232)), top: r.bottom + 4 });
    }
    setOpen((o) => !o);
  };

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!menuRef.current?.contains(t) && !btnRef.current?.contains(t)) close();
    };
    const onScroll = (e: Event) => { if (!menuRef.current?.contains(e.target as Node)) close(); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { close(); btnRef.current?.focus(); } };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", close);
    };
  }, [open]);

  const select = (v: string) => {
    if (multiple) onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v]);
    else { onChange([v]); setOpen(false); btnRef.current?.focus(); }
  };

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={toggle}
        className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border px-3 py-1.5 text-label transition-colors ${
          active ? "border-accent bg-accent-subtle text-accent" : "border-border-strong bg-page text-primary hover:bg-subtle"
        }`}
      >
        {label}
        <ChevronDown aria-hidden="true" className="h-3.5 w-3.5" />
      </button>
      {open && (
        <div
          ref={menuRef}
          id={menuId}
          style={{ position: "fixed", left: pos.left, top: pos.top }}
          className="z-40 max-h-72 w-[224px] overflow-y-auto rounded-lg border border-border bg-page py-1 shadow-sm"
        >
          {options.map((o) => {
            const selected = value.includes(o.value);
            return (
              <button
                key={o.value}
                type="button"
                role={multiple ? "menuitemcheckbox" : "menuitemradio"}
                aria-checked={selected}
                onClick={() => select(o.value)}
                className={`flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-body hover:bg-hover ${
                  selected ? "text-accent" : "text-primary"
                } ${multiple ? "font-mono text-caption" : ""}`}
              >
                <span className="truncate">{o.label}</span>
                {selected && <Check aria-hidden="true" className="h-4 w-4 shrink-0" />}
              </button>
            );
          })}
        </div>
      )}
    </>
  );
}
