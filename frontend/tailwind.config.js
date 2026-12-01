/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    './app/**/*.{js,ts,jsx,tsx,mdx}',
    './components/**/*.{js,ts,jsx,tsx,mdx}',
    './lib/**/*.{js,ts,jsx,tsx,mdx}',
  ],
  theme: {
    extend: {
      colors: {
        jarvis: {
          bg: '#0a0a0f',
          surface: '#111118',
          border: '#1e1e2e',
          // Contrast (WCAG AA needs 4.5:1 for normal text): accent with white text 6.3:1; muted on the dark surfaces about 7:1.
          // (Previously #6366f1 with white = 4.47:1 and #64748b = about 3.9:1.)
          accent: '#4f46e5',
          'accent-dim': '#4338ca',
          text: '#e2e8f0',
          muted: '#94a3b8',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', 'sans-serif'],
        mono: ['JetBrains Mono', 'Fira Code', 'monospace'],
      },
    },
  },
  plugins: [],
}
