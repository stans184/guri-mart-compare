/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        paper: { DEFAULT: "#F4EFE6", deep: "#EAE2D3", edge: "#D9CEBB" },
        ink: { DEFAULT: "#1B1A17", soft: "#5A554C", faint: "#8D867A" },
        tag: { DEFAULT: "#FFD43B", deep: "#F5B700" },
        sale: { DEFAULT: "#E5391B", soft: "#FBE3DC" },
        fresh: { DEFAULT: "#2F7D5B", soft: "#DCEFE4" },
        store: {
          coupang: "#D9480F",
          daiso: "#C2255C",
          emart: "#D99E00",
          lotte: "#1C6FD6",
        },
      },
      fontFamily: {
        display: ['"Black Han Sans"', '"IBM Plex Sans KR"', "sans-serif"],
        sans: ['"IBM Plex Sans KR"', "sans-serif"],
        mono: ['"IBM Plex Mono"', '"IBM Plex Sans KR"', "monospace"],
      },
      boxShadow: {
        tag: "4px 4px 0 0 #1B1A17",
        "tag-sm": "2px 2px 0 0 #1B1A17",
      },
      keyframes: {
        rise: {
          "0%": { opacity: "0", transform: "translateY(10px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
        scan: {
          "0%": { transform: "translateX(-100%)" },
          "100%": { transform: "translateX(250%)" },
        },
        "toast-in": {
          "0%": { opacity: "0", transform: "translateY(-12px) rotate(-1deg)" },
          "100%": { opacity: "1", transform: "translateY(0) rotate(-1deg)" },
        },
      },
      animation: {
        rise: "rise 0.45s cubic-bezier(0.2, 0.7, 0.2, 1) both",
        scan: "scan 1.6s ease-in-out infinite",
        "toast-in": "toast-in 0.3s ease-out both",
      },
    },
  },
  plugins: [],
};
