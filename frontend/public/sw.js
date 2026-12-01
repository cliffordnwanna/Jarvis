// JARVIS service worker.
//
// What it does: caches the app's immutable static files and shows an offline page when a navigation fails.
// What it deliberately does NOT do: touch any request to another origin (the API), any non-GET request, or any request for data, so
// streaming answers, dictation and read-aloud are never intercepted. (The previous worker relayed EVERY request through fetch() and
// cached nothing: all cost, no benefit.)
// Push notifications (reminders) will be added here later; they need the app installed to the iPhone Home Screen.

const VERSION = 'v2'
const STATIC_CACHE = `jarvis-static-${VERSION}`
const OFFLINE_URL = '/offline.html'

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE)
      .then((cache) => cache.addAll([OFFLINE_URL, '/icon-192.png', '/icon-512.png']))
      .then(() => self.skipWaiting())
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key.startsWith('jarvis-') && key !== STATIC_CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  )
})

self.addEventListener('fetch', (event) => {
  const request = event.request
  if (request.method !== 'GET') return
  const url = new URL(request.url)
  if (url.origin !== self.location.origin) return          // never touch the API

  if (request.mode === 'navigate') {
    // Always try the network first; only when it fails show the offline page.
    event.respondWith(fetch(request).catch(() => caches.match(OFFLINE_URL)))
    return
  }

  // Hashed build files never change, so they can be served from the cache.
  if (url.pathname.startsWith('/_next/static/') || url.pathname.startsWith('/icon-')) {
    event.respondWith(
      caches.match(request).then((hit) => hit || fetch(request).then((response) => {
        if (response.ok) {
          const copy = response.clone()
          caches.open(STATIC_CACHE).then((cache) => cache.put(request, copy))
        }
        return response
      }))
    )
  }
  // Everything else falls through to the browser, untouched.
})
