// Exercise the compiled single-file distribution in a simulated DOM.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { JSDOM } from 'jsdom'

const hosted = process.argv.includes('--site')
const path = new URL(
  hosted ? '../../artifacts/public-demo/dist/index.html' : '../../artifacts/RootIQ-demo.html',
  import.meta.url,
)
const html = await readFile(path, 'utf8')
const { window } = new JSDOM(html, { url: hosted ? 'https://rootiq.example/rootiq-demo/' : path.href })
const { document } = window
const requests = []
Object.assign(globalThis, {
  window, document, MutationObserver: window.MutationObserver,
  fetch: async url => { requests.push(url); throw new Error('Unexpected network request') },
})
const select = query => document.querySelector(query)
async function waitFor(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return
    await new Promise(resolve => setTimeout(resolve, 20))
  }
  assert.fail('Dashboard did not reach the expected state: ' + check)
}
try {
  assert.equal(select('script[src], link[href], img[src]'), null)
  assert.match(select('style').textContent, /data:font\/woff2;base64,/)
  const source = select('script[type="module"]').textContent
  await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'))
  await waitFor(() => select('.lead h3')?.textContent === 'checkoutservice')
  assert.equal(select('.meta').textContent, hosted ? 'Interactive demo' : 'Offline demo')
  assert.equal(select('a[href="/docs"]'), null)
  assert.match(select('footer').textContent, /Synthetic data/)
  const slider = select('input[type="range"]')
  const setTime = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
  function seek(t) {
    setTime.call(slider, String(t))
    slider.dispatchEvent(new window.Event('change', { bubbles: true }))
  }
  assert.equal(slider.value, '420')
  seek(419)
  await waitFor(() => select('.diagnosis h3')?.textContent === 'Collecting evidence')
  seek(680)
  await waitFor(() => select('.lead h3')?.textContent === 'No qualifying shift')
  assert.deepEqual(requests, [])
  console.log('Verified ' + (hosted ? 'hosted' : 'offline') + ' ranking, rewind and abstention without network requests.')
} finally {
  window.close()
}
