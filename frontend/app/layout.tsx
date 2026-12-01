import type { Metadata, Viewport } from 'next'
import './globals.css'
import 'leaflet/dist/leaflet.css'

export const metadata: Metadata = {
  title: 'JARVIS',
  description: 'Your personal AI',
  manifest: '/manifest.json',
  // An explicit icon: without one the browser requests /favicon.ico, which did not exist (a 404 in the console).
  icons: { icon: '/icon-192.png', apple: '/icon-192.png' },
}

// One viewport tag, produced by Next. (A hand-written tag next to it produced two.) Pinch-zoom stays ON: the old
// maximum-scale=1 / user-scalable=no blocked it, which fails WCAG 1.4.4. iOS does not zoom on focus because inputs are 16px.
export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  viewportFit: 'cover',
  interactiveWidget: 'resizes-content',
  themeColor: '#0a0a0f',
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <head>
        {/* iOS ignores manifest.json's icons for the home-screen icon --
            needs its own apple-touch-icon link, and apple-mobile-web-app-
            capable for the standalone (no browser chrome) launch mode. */}
        <meta name="apple-mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
        <meta name="apple-mobile-web-app-title" content="JARVIS" />
        <link rel="apple-touch-icon" href="/icon-192.png" />
      </head>
      <body>{children}</body>
    </html>
  )
}
