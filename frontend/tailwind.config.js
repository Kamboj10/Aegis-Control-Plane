/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        void: "#05080d",
        abyss: "#070c14",
        panel: "#0b1420",
        raised: "#101c2b",
        stroke: "#1a2b3f",
        "stroke-bright": "#27435f",
        ink: "#e6f1ff",
        muted: "#7d93ab",
        faint: "#4a6076",
        signal: "#22d3ee",
        "signal-dim": "#0e7490",
        lime: "#a3e635",
        amber: "#fbbf24",
        danger: "#f87171",
        violet: "#a78bfa",
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "monospace"],
      },
      boxShadow: {
        glow: "0 0 24px -6px rgba(34, 211, 238, 0.45)",
        "glow-sm": "0 0 14px -4px rgba(34, 211, 238, 0.5)",
        panel: "0 24px 60px -32px rgba(0, 0, 0, 0.9)",
      },
      keyframes: {
        "fade-in": {
          "0%": { opacity: "0" },
          "100%": { opacity: "1" },
        },
        "rise": {
          "0%": { opacity: "0", transform: "translateY(8px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
        "pulse-dot": {
          "0%, 100%": { opacity: "1", transform: "scale(1)" },
          "50%": { opacity: "0.35", transform: "scale(0.8)" },
        },
        scan: {
          "0%": { transform: "translateY(-100%)" },
          "100%": { transform: "translateY(400%)" },
        },
        spin: {
          to: { transform: "rotate(360deg)" },
        },
      },
      animation: {
        "fade-in": "fade-in 220ms ease-out both",
        rise: "rise 260ms cubic-bezier(0.16, 1, 0.3, 1) both",
        "pulse-dot": "pulse-dot 2s ease-in-out infinite",
        scan: "scan 5s linear infinite",
      },
    },
  },
  plugins: [],
};
