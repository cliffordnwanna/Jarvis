import { chromium, devices } from '@playwright/test'
const browser = await chromium.launch()
for (const [label, opts] of [['phone 390x844', { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 3 }], ['desktop 1280x800', { viewport: { width: 1280, height: 800 } }]]) {
  const ctx = await browser.newContext(opts)
  const page = await ctx.newPage()
  await page.goto('https://jarvis-eta-self.vercel.app/login', { waitUntil: 'networkidle' })
  await page.waitForSelector('form#auth-sign-in', { timeout: 15000 })
  await page.waitForTimeout(800)
  const m = await page.evaluate(() => {
    const form = document.querySelector('form#auth-sign-in')
    const wrapper = form.closest('div[class*="min-h-"]')
    const card = wrapper.parentElement
    const root = parseFloat(getComputedStyle(document.documentElement).fontSize)
    return { rootPx: root, wrapperClass: wrapper.className, wrapperHeightPx: Math.round(wrapper.getBoundingClientRect().height),
             contentHeightPx: Math.round(wrapper.scrollHeight), authBlockPx: Math.round(wrapper.firstElementChild.getBoundingClientRect().height), cardHeightPx: Math.round(card.getBoundingClientRect().height) }
  })
  console.log(label, JSON.stringify(m), '=> content in rem:', (m.authBlockPx / m.rootPx).toFixed(2))
  await ctx.close()
}
await browser.close()
