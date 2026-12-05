interface LogoProps { size?: "sm" | "lg"; className?: string }

/** Text + compass icon. Replace the inline SVG with a real asset when available. */
export default function Logo({ size = "sm", className = "" }: LogoProps) {
  const lg = size === "lg";
  return (
    <span className={`inline-flex items-center ${lg ? "gap-3" : "gap-2"} ${className}`}>
      <svg
        aria-hidden="true"
        viewBox="0 0 32 32"
        className={lg ? "h-9 w-9 sm:h-10 sm:w-10" : "h-5 w-5"}
        fill="none"
      >
        <circle cx="16" cy="16" r="14" stroke="var(--text-primary)" strokeWidth="2" />
        <path d="M21 11 L17.5 17.5 L10.5 21 L14 14.5 Z" fill="var(--accent)" />
      </svg>
      <span className={`tracking-tight text-primary ${lg ? "text-4xl font-semibold leading-[44px] sm:text-display" : "text-wordmark"}`}>
        Code<span className="text-accent">Atlas</span>
      </span>
    </span>
  );
}
