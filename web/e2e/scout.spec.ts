// The three end-to-end flows in SPEC.md's Testing Strategy, against the production build with the backend
// mocked at the network layer: an example opens, a question runs, and a 429 leaves the examples usable.
// The responses are the unit tests' synthetic fixtures, never values from the store (Open Question 3).

import { expect, test, type Page, type Route } from '@playwright/test'

import { anExample, aResponse } from '../src/__tests__/fixtures'
import { CAVEAT } from '../src/lib/copy'

const QUESTION = 'Flat, unforested land within 15 km of a lit area in Weld County'

function json(route: Route, body: unknown, status = 200, headers: Record<string, string> = {}) {
  return route.fulfill({ status, contentType: 'application/json', headers, body: JSON.stringify(body) })
}

let unexpected: string[] = []

/** Serve /examples, and refuse and record any other API request a test doesn't answer itself. */
async function mockBackend(page: Page): Promise<void> {
  await page.route(/\/(scout|cells|health)(\/|\.|\?|$)/, async (route) => {
    unexpected.push(`${route.request().method()} ${route.request().url()}`)
    await route.abort('blockedbyclient')
  })
  await page.route('**/examples', (route) => json(route, [anExample()]))
}

async function expectCaveatAndAttributions(page: Page): Promise<void> {
  await expect(page.locator('.caveat')).toHaveText(CAVEAT)
  await expect(page.locator('.attribution a').first()).toBeVisible()
}

// A test's own routes are added after these, and Playwright tries the newest route first.
test.beforeEach(async ({ page }) => {
  unexpected = []
  await mockBackend(page)
})

test.afterEach(() => {
  expect(unexpected).toEqual([])
})

test('an example opens at once, with its candidates and evidence card', async ({ page }) => {
  let scoutCalls = 0
  await page.route('**/scout', (route) => {
    scoutCalls += 1
    return route.abort()
  })
  await page.goto('/')

  await expect(page.getByText('Map unavailable: no Mapbox token is set.')).toBeVisible()
  await page.getByRole('button', { name: anExample().question }).click()

  await expect(page.getByText('Example answer (cached)')).toBeVisible()
  const list = page.locator('.candidate-list')
  await expect(list.locator('li')).toHaveCount(1)
  await expect(list).toContainText('Example County')
  await expect(list).toContainText('454U_863L')

  await list.locator('li button').first().click()
  const card = page.locator('.evidence-card')
  await expect(card.getByRole('heading', { level: 2 })).toHaveText('Candidate 1: Example County')
  await expect(card).toContainText('1.9°')
  await expect(card.getByRole('meter')).toHaveCount(3)
  await expectCaveatAndAttributions(page)
  expect(scoutCalls).toBe(0)
})

test('a question runs and shows the interpretation, steps and usage', async ({ page }) => {
  const sent: unknown[] = []
  await page.route('**/scout', async (route) => {
    sent.push(route.request().postDataJSON())
    await json(route, aResponse())
  })
  await page.goto('/')

  await page.getByLabel('Ask about land in Colorado').fill(QUESTION)
  await page.getByLabel('Ask about land in Colorado').press('Enter')

  await expect(page.locator('.interpretation')).toContainText('eastern Colorado preset')
  await expect(page.locator('.interpretation')).toContainText('slope p90 <= 5.0°')
  await expect(page.getByText('Example answer (cached)')).toHaveCount(0)

  const steps = page.locator('.results .steps')
  await expect(steps.locator('summary')).toHaveText('Steps: 1 tool call')
  await steps.locator('summary').click()
  await expect(steps.locator('li')).toContainText('resolve_area')
  await expect(steps.locator('li')).toContainText('812 cells')
  await expect(page.locator('.usage')).toHaveText('$0.006 · 6.4 s · Haiku 5.5')
  await expectCaveatAndAttributions(page)
  expect(sent).toEqual([{ question: QUESTION }])
})

test('a 429 shows the rate-limit message and the examples still open', async ({ page }) => {
  await page.route('**/scout', (route) =>
    json(
      route,
      {
        error: 'rate_limited',
        reason: null,
        message: "That's 5 live questions this hour from one address without an access key.",
        steps: [],
        usage: null,
      },
      429,
      { 'Retry-After': '720' },
    ),
  )
  await page.goto('/')

  await page.getByLabel('Ask about land in Colorado').fill(QUESTION)
  await page.getByRole('button', { name: 'Ask', exact: true }).click()

  const alert = page.getByRole('alert')
  await expect(alert).toContainText('Hourly limit reached')
  await expect(alert).toContainText("That's 5 live questions this hour")
  await expect(alert).toContainText('You can ask again in 12 min.')
  await expect(alert).toContainText('An access key raises the limit.')
  await expectCaveatAndAttributions(page)

  await page.getByRole('button', { name: anExample().question }).click()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByText('Example answer (cached)')).toBeVisible()
  await expect(page.locator('.candidate-list li')).toHaveCount(1)
})
