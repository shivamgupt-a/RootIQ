// Exercise the two release builds in a fresh headless Chrome profile.
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const [mode, port = '8000'] = process.argv.slice(2)
assert.ok(['api', 'offline'].includes(mode), 'Expected api [port] or offline')
assert.match(port, /^\d{1,5}$/)
const offline = mode === 'offline'
const origin = 'http://127.0.0.1:' + port
const url = offline ? new URL('../../artifacts/RootIQ-demo.html', import.meta.url).href : origin
const output = new URL('../../artifacts/screenshots/' + mode + '/', import.meta.url)
await mkdir(output, { recursive: true })

if (!offline) {
  const health = await (await fetch(origin + '/health')).json()
  assert.equal(health.recordings, 0, 'Run against the synthetic analysis_app only')
}

async function review(browser, viewport) {
  const page = await browser.newPage({ viewport, offline })
  page.setDefaultTimeout(10000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('response', response => {
    if (response.status() >= 400) errors.push(response.status() + ' ' + response.url())
  })
  await page.route('**/*', route => {
    const target = new URL(route.request().url())
    if (target.href === url || (!offline && target.origin === origin)) return route.continue()
    errors.push('Unexpected request to ' + target.origin)
    return route.abort()
  })
  const button = name => page.getByRole('button', { name, exact: true })
  const heading = name => page.getByRole('heading', { name, exact: true }).waitFor()
  const slider = page.getByRole('slider', { name: 'Playback position' })
  const capture = async state => {
    const path = fileURLToPath(new URL(viewport.width + '-' + state + '.png', output))
    await page.screenshot({ path, fullPage: true, animations: 'disabled' })
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
    assert.equal(overflow, 0, state + ' overflows at ' + viewport.width + 'px')
    const clipped = await page.locator('.ranking .scroll, .topology .scroll').evaluateAll(
      panels => panels.some(panel => panel.scrollWidth > panel.clientWidth))
    assert.equal(clipped, false, state + ' panel needs horizontal scrolling')
  }
  try {
    await page.goto(url)
    await heading('checkoutservice')
    await page.getByText(offline ? 'Offline demo' : 'API connected', { exact: true }).waitFor()
    assert.equal(await slider.inputValue(), '420')
    assert.ok(await page.evaluate(async () => {
      await document.fonts.ready
      return document.fonts.check('14px Inter')
    }), 'Dashboard font failed to load')
    await capture('investigation')
    await slider.press('ArrowLeft')
    await heading('Collecting evidence')
    assert.equal(await slider.inputValue(), '419')
    assert.equal(await page.locator('.ranking tbody').count(), 0)
    await capture('pending')
    await slider.press('ArrowRight')
    await heading('checkoutservice')
    await button('Expand chart').click()
    await page.getByRole('dialog').waitFor()
    await button('Close chart').click()
    await page.locator('.summary button.ref').click()
    await heading('Metric evidence')
    await page.locator('.metric button[aria-expanded=true]').waitFor()
    await page.getByText('Samples before / after', { exact: true }).waitFor()
    await capture('evidence')
    await button('Service map').click()
    await heading('Reference dependencies')
    assert.equal(await button('Focus on checkoutservice').getAttribute('aria-pressed'), 'true')
    await capture('map')
    if (offline) {
      await button('Investigation').click()
      await button('Next event time').click()
      await button('Next event time').click()
      await heading('No qualifying shift')
      assert.equal(await slider.inputValue(), '680')
      await capture('abstained')
    }
    assert.deepEqual(errors, [])
    console.log(mode, viewport.width, 'px passed')
  } catch (error) {
    const path = fileURLToPath(new URL(viewport.width + '-failure.png', output))
    await page.screenshot({ path, fullPage: true }).catch(() => {})
    console.error(errors)
    throw error
  } finally {
    await page.close()
  }
}

const browser = await chromium.launch({ channel: 'chrome' })
try {
  console.log('Chrome', browser.version())
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 900, height: 1024 },
    { width: 390, height: 844 },
  ]) {
    await review(browser, viewport)
  }
} finally {
  await browser.close()
}
