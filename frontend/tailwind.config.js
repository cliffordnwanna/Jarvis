/** @type {import('tailwindcss').Config} */
// Design tokens (UI pass A1). Use these, never Tailwind's palette colours, arbitrary pixel text sizes or half-step spacing:
// tests/tokens.test.mjs fails the build on gray-*, red-*, text-[10px], px-2.5 and the like.
//   spacing  Tailwind's 4px scale, whole steps only: 1 2 3 4 6 8 (4 8 12 16 24 32 px)
//   text     xs 12 · sm 14 · base 16 · lg 20 · title 28, weights 400 (normal) / 600 (semibold)
//   radius   lg 8 · xl 12 · 2xl 16 · full
//   targets  44px minimum (h-11 / min-w-[44px]); list rows 56px (min-h-14)
module.exports = {
  content: [
    './app/**/*.{js,ts,jsx,tsx,mdx}',
    './components/**/*.{js,ts,jsx,tsx,mdx}',
    './lib/**/*.{js,ts,jsx,tsx,mdx}',
  ],
  theme: {
    extend: {
      // Values live in lib/tokens.json (also read by the Supabase Auth UI theme). Roles and contrast (WCAG AA 4.5:1), on bg/surface:
      //   bg, surface, raised (cards/menus on surface), border, border-strong, scrim (backdrop behind drawers)
      //   accent        fills only: white text on it 6.3:1          accent-dim   its hover/pressed fill
      //   link          accent-coloured TEXT (links, active labels) 9.6:1
      //   text 15:1 · muted 7:1 · danger (text) 6.4:1 · danger-strong (fills: white on it 4.8:1) · success 9.5:1 · warning 11:1
      colors: { jarvis: require('./lib/tokens.json').colors },
      fontSize: {
        lg: ['20px', { lineHeight: '28px' }],
        title: ['28px', { lineHeight: '34px', fontWeight: '600' }],
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', 'sans-serif'],
        mono: ['JetBrains Mono', 'Fira Code', 'monospace'],
      },
    },
  },
  plugins: [],
}
