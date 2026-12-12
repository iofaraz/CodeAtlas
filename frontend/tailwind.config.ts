import type { Config } from "tailwindcss";

// All values reference CSS variables defined in app/globals.css (single source of truth).
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        page: "var(--bg-page)",
        subtle: "var(--bg-subtle)",
        hover: "var(--bg-hover)",
        "accent-subtle": "var(--bg-accent-subtle)",
        primary: "var(--text-primary)",
        secondary: "var(--text-secondary)",
        tertiary: "var(--text-tertiary)",
        accent: "var(--accent)",
        "accent-hover": "var(--accent-hover)",
        border: "var(--border)",
        "border-strong": "var(--border-strong)",
      },
      borderRadius: { sm: "var(--radius-sm)", md: "var(--radius-md)", lg: "var(--radius-lg)" },
      fontFamily: {
        sans: ["Inter Variable", "Inter", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono Variable", "JetBrains Mono", "ui-monospace", "monospace"],
      },
      fontSize: {
        display: ["44px", { lineHeight: "52px", fontWeight: "600" }],
        heading: ["20px", { lineHeight: "28px", fontWeight: "600" }],
        wordmark: ["18px", { lineHeight: "24px", fontWeight: "600" }],
        title: ["18px", { lineHeight: "26px", fontWeight: "500" }],
        input: ["16px", { lineHeight: "24px" }],
        body: ["14px", { lineHeight: "22px" }],
        label: ["13px", { lineHeight: "18px", fontWeight: "500" }],
        caption: ["12px", { lineHeight: "16px" }],
      },
    },
  },
  plugins: [],
};
export default config;
