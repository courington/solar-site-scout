// Records the README demo (SPEC.md, README and Demo) on the deployed site: the flagship question typed and
// answered live, its candidates, the top cell's evidence card, the steps and the usage line. Captions and a
// pointer are drawn into the page, so they are part of the video. The wait for the agent is sped up.
//
// Writes docs/demo.mp4, docs/demo.gif, docs/demo.vtt and docs/demo-transcript.md. It asks one live question,
// which spends model budget (about $0.003) and counts toward the visitors' hourly limit and daily cap: run it
// through the record-demo skill (.claude/skills/record-demo), which says when to ask first.
//
// Run: cd web && npm run demo   (needs ffmpeg with libx264 on PATH, and `npx playwright install --only-shell chromium`)
// Rehearse for free: DEMO_DRY_RUN=1 npm run demo. The browser answers /scout itself with the stored flagship
// example after a pause, so nothing reaches the model, and the files go to web/test-results/demo/ instead.

import { spawnSync } from 'node:child_process'
import { mkdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { dirname, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { chromium, type Locator, type Page } from '@playwright/test'

const SITE = process.env.DEMO_SITE_URL ?? 'https://solar-site-scout-production.up.railway.app'
const API = process.env.DEMO_API_URL ?? 'https://courington--sitescout.us-east.modal.run'
const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const DRY_RUN = process.env.DEMO_DRY_RUN === '1'
const RAW = resolve(REPO, 'web/test-results/demo')
const OUT = DRY_RUN ? `${RAW}/out` : resolve(process.env.DEMO_OUT_DIR ?? `${REPO}/docs`)

// The flagship question (SPEC.md, Success Criteria 3), as the first example button words it.
const QUESTION =
  'Find flat, unforested land within 10 km of existing development in eastern Colorado that could suit utility-scale solar'

const WIDTH = 1280
const HEIGHT = 800
const PANEL_WIDTH = 420 // the left panel (.panel); captions sit over the map, beside it
const WAIT_SHOWN_S = 3 // how long the agent's run lasts in the video, whatever it took
// The README GIF links to the mp4, so it trades smoothness for size: about 8 MB for a minute.
const GIF_WIDTH = 800
const GIF_FPS = 6
const GIF_COLORS = 96

interface Cue {
  start: number
  end: number
  text: string
}

/** The overlay drawn into the page: a caption bar over the map and a pointer, since a recording has no cursor. */
function installOverlay(panelWidth: number): void {
  const setup = () => {
    const style = document.createElement('style')
    style.textContent = `
      #demo-caption { position: fixed; left: ${panelWidth + 24}px; right: 24px; bottom: 14px; z-index: 2147483646;
        display: flex; justify-content: center; pointer-events: none; transition: opacity 250ms; opacity: 0; }
      #demo-caption span { max-width: 760px; padding: 12px 18px; border-radius: 8px; background: rgba(17, 24, 39, 0.88);
        color: #fff; font: 500 18px/1.4 system-ui, -apple-system, sans-serif; text-align: center;
        box-shadow: 0 4px 16px rgba(0, 0, 0, 0.25); }
      #demo-pointer { position: fixed; left: 0; top: 0; width: 22px; height: 22px; margin: -11px 0 0 -11px;
        z-index: 2147483647; pointer-events: none; border-radius: 50%; border: 2px solid #111827;
        background: rgba(255, 255, 255, 0.75); box-shadow: 0 1px 4px rgba(0, 0, 0, 0.35);
        transition: transform 650ms cubic-bezier(0.4, 0, 0.2, 1); }
      #demo-pointer.pulse::after { content: ''; position: absolute; inset: -2px; border-radius: 50%;
        border: 2px solid #111827; animation: demo-pulse 450ms ease-out; }
      @keyframes demo-pulse { from { transform: scale(1); opacity: 1 } to { transform: scale(2.6); opacity: 0 } }`
    document.head.append(style)
    const caption = document.createElement('div')
    caption.id = 'demo-caption'
    caption.append(document.createElement('span'))
    const pointer = document.createElement('div')
    pointer.id = 'demo-pointer'
    pointer.style.transform = `translate(${window.innerWidth - 60}px, ${window.innerHeight - 60}px)`
    document.body.append(caption, pointer)
    Object.assign(window, {
      demoCaption(text: string) {
        caption.style.opacity = text ? '1' : '0'
        if (text) caption.firstElementChild!.textContent = text
      },
      demoPointer(x: number, y: number) {
        pointer.style.transform = `translate(${x}px, ${y}px)`
      },
      demoPulse() {
        pointer.classList.remove('pulse')
        void pointer.offsetWidth
        pointer.classList.add('pulse')
      },
    })
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup)
  else setup()
}

type OverlayWindow = Window & {
  demoCaption(text: string): void
  demoPointer(x: number, y: number): void
  demoPulse(): void
}

class Director {
  readonly cues: Cue[] = []
  private readonly t0 = Date.now()
  private readonly page: Page

  constructor(page: Page) {
    this.page = page
  }

  /** Seconds since the page, and so the raw video, started. */
  now(): number {
    return (Date.now() - this.t0) / 1000
  }

  async say(text: string, holdMs = 0): Promise<void> {
    this.endCue()
    this.cues.push({ start: this.now(), end: Number.NaN, text })
    await this.page.evaluate((t) => (window as unknown as OverlayWindow).demoCaption(t), text)
    await this.page.waitForTimeout(holdMs)
  }

  endCue(): void {
    const last = this.cues.at(-1)
    if (last && Number.isNaN(last.end)) last.end = this.now()
  }

  /** Glide the pointer to an element's center and hover it there. */
  async point(target: Locator): Promise<void> {
    await target.scrollIntoViewIfNeeded()
    const box = await target.boundingBox()
    if (!box) throw new Error(`Can't point at an element that isn't visible: ${target.toString()}`)
    const x = box.x + Math.min(box.width / 2, 160)
    const y = box.y + box.height / 2
    await this.page.evaluate(({ px, py }) => (window as unknown as OverlayWindow).demoPointer(px, py), { px: x, py: y })
    await this.page.mouse.move(x, y, { steps: 12 })
    await this.page.waitForTimeout(700)
  }

  async click(target: Locator): Promise<void> {
    await this.point(target)
    await this.page.evaluate(() => (window as unknown as OverlayWindow).demoPulse())
    await target.click()
  }

  /** Scroll the panel smoothly so an element is in view. */
  async reveal(target: Locator, block: ScrollLogicalPosition = 'center'): Promise<void> {
    await target.evaluate((el, b) => el.scrollIntoView({ behavior: 'smooth', block: b }), block)
    await this.page.waitForTimeout(900)
  }
}

function run(command: string, args: string[]): void {
  const result = spawnSync(command, args, { stdio: ['ignore', 'ignore', 'pipe'], encoding: 'utf8' })
  if (result.error) throw new Error(`${command} didn't start (is it installed and on PATH?): ${result.error.message}`)
  if (result.status !== 0) throw new Error(`${command} failed:\n${result.stderr.slice(-2000)}`)
}

function timestamp(seconds: number): string {
  const ms = Math.max(0, Math.round(seconds * 1000))
  const pad = (n: number, w = 2) => String(n).padStart(w, '0')
  return `${pad(Math.floor(ms / 3_600_000))}:${pad(Math.floor(ms / 60_000) % 60)}:${pad(Math.floor(ms / 1000) % 60)}.${pad(ms % 1000, 3)}`
}

/** Wake the backend before recording, so a cold start doesn't land in the video. Neither call uses the model.
 * Returns the stored flagship answer, which a dry run serves in place of a live one. */
async function warmUp(): Promise<unknown> {
  let examples: { question: string; response: unknown }[] = []
  for (const path of ['/health', '/examples']) {
    const response = await fetch(`${API}${path}`, { signal: AbortSignal.timeout(120_000) })
    if (!response.ok) throw new Error(`${API}${path} answered ${response.status}; the backend isn't ready`)
    if (path === '/examples') examples = (await response.json()) as typeof examples
  }
  const flagship = examples.find((e) => e.question === QUESTION)
  if (!flagship) throw new Error(`/examples has no answer to the flagship question; QUESTION is out of date`)
  return flagship.response
}

async function record(stored: unknown): Promise<{ raw: string; cues: Cue[]; cut: [number, number, number, number]; usage: string }> {
  rmSync(RAW, { recursive: true, force: true })
  mkdirSync(RAW, { recursive: true })
  const browser = await chromium.launch({ args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] })
  try {
    const context = await browser.newContext({
      viewport: { width: WIDTH, height: HEIGHT },
      recordVideo: { dir: RAW, size: { width: WIDTH, height: HEIGHT } },
      colorScheme: 'light',
    })
    await context.addInitScript(installOverlay, PANEL_WIDTH)
    const page = await context.newPage()
    if (DRY_RUN) {
      await page.route('**/scout', async (route) => {
        await new Promise((r) => setTimeout(r, 9000))
        await route.fulfill({ json: stored })
      })
    }
    const video = page.video()
    const d = new Director(page)

    await page.goto(SITE)
    const box = page.getByLabel('Ask about land in Colorado')
    await box.waitFor()
    await page.locator('.mapboxgl-canvas').waitFor()
    await page.getByRole('button', { name: QUESTION }).waitFor()
    await page.waitForTimeout(2500) // map tiles and the cell grid
    const start = d.now() - 0.2

    await d.say('sitescout screens Colorado for utility-scale solar candidates, one ~10 km cell at a time.', 3800)
    await d.say('Ask in plain English.')
    await d.click(box)
    await box.pressSequentially(QUESTION, { delay: 28 })
    await page.waitForTimeout(600)

    await d.say('A Pydantic AI agent answers with typed tools over a local store of Major TOM data.')
    await d.click(page.getByRole('button', { name: 'Ask', exact: true }))
    await page.locator('.running').waitFor()
    await page.waitForTimeout(2200)
    await d.say('The agent picks the area, filters on slope, vegetation and nearby development, then ranks. (Sped up.)')
    const fastFrom = d.now()
    const answered = page.locator('.interpretation')
    const refused = page.getByRole('alert')
    await answered.or(refused).first().waitFor({ timeout: 120_000 })
    if (await refused.isVisible()) throw new Error(`The site refused the question: ${await refused.innerText()}`)
    const fastTo = d.now()
    await page.waitForTimeout(900)

    await d.say('First, how the question was read: the area, each constraint, and what was not evaluated.')
    await d.reveal(answered, 'start')
    await page.waitForTimeout(4200)

    const rows = page.locator('.candidate-list li button')
    await d.say('Candidates on the map and in the list, ranked by a relative score. It isn’t a probability.')
    await d.reveal(page.locator('.candidate-list'), 'start')
    for (const i of [0, 1, 2]) await d.point(rows.nth(i))
    await page.waitForTimeout(800)

    await d.say('The top cell’s evidence card: terrain, nighttime light, vegetation and the terms of its score.')
    await d.click(rows.first())
    const card = page.locator('.evidence-card')
    await card.waitFor()
    await d.reveal(card, 'start')
    await page.waitForTimeout(3000)
    await d.reveal(card.getByRole('heading', { name: /^Development/ }), 'start')
    await page.waitForTimeout(2600)

    const steps = page.locator('.results .steps')
    await d.say('The steps: each tool the agent called and how many cells it kept.')
    await d.reveal(steps, 'start')
    await d.click(steps.locator('summary'))
    await page.waitForTimeout(600)
    await d.reveal(steps, 'start')
    await page.waitForTimeout(3600)

    const usage = page.locator('.usage')
    await d.say('The usage line: what this question cost, how long it took, and the model.')
    await d.reveal(usage)
    await d.point(usage)
    await page.waitForTimeout(2600)

    await d.say('Screening only: not an engineering, permitting or interconnection assessment.')
    await d.reveal(page.locator('.caveat'))
    await page.waitForTimeout(3600)
    await d.say('')
    d.cues.pop()
    const end = d.now()

    const usageText = (await usage.innerText()).trim()
    await context.close()
    if (!video) throw new Error('Playwright made no video')
    return { raw: await video.path(), cues: d.cues, cut: [start, fastFrom, fastTo, end], usage: usageText }
  } finally {
    await browser.close()
  }
}

/** Cut the raw recording to the demo, sped up while the agent runs, and write the mp4, GIF and captions. */
function encode(raw: string, cues: Cue[], [start, fastFrom, fastTo, end]: [number, number, number, number], usage: string): void {
  const factor = Math.max(1, (fastTo - fastFrom) / WAIT_SHOWN_S)
  const at = (t: number): number => {
    const c = Math.min(Math.max(t, start), end)
    if (c <= fastFrom) return c - start
    if (c <= fastTo) return fastFrom - start + (c - fastFrom) / factor
    return fastFrom - start + (fastTo - fastFrom) / factor + (c - fastTo)
  }
  mkdirSync(OUT, { recursive: true })
  const mp4 = `${OUT}/demo.mp4`
  const f = (n: number) => n.toFixed(3)
  const filter = [
    '[0:v]split=3[a][b][c]',
    `[a]trim=start=${f(start)}:end=${f(fastFrom)},setpts=PTS-STARTPTS[v0]`,
    `[b]trim=start=${f(fastFrom)}:end=${f(fastTo)},setpts=(PTS-STARTPTS)/${f(factor)}[v1]`,
    `[c]trim=start=${f(fastTo)}:end=${f(end)},setpts=PTS-STARTPTS[v2]`,
    '[v0][v1][v2]concat=n=3:v=1:a=0,fps=30,format=yuv420p[out]',
  ].join(';')
  run('ffmpeg', ['-y', '-v', 'error', '-i', raw, '-filter_complex', filter, '-map', '[out]', '-an',
    '-c:v', 'libx264', '-preset', 'slow', '-crf', '20', '-movflags', '+faststart', mp4])
  run('ffmpeg', ['-y', '-v', 'error', '-i', mp4, '-filter_complex',
    `fps=${GIF_FPS},scale=${GIF_WIDTH}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=${GIF_COLORS}:stats_mode=diff[p];` +
      '[b][p]paletteuse=dither=none:diff_mode=rectangle',
    `${OUT}/demo.gif`])

  const shown = cues.map((c) => ({ start: at(c.start), end: at(c.end), text: c.text })).filter((c) => c.end > c.start)
  writeFileSync(
    `${OUT}/demo.vtt`,
    `WEBVTT\n\n${shown.map((c) => `${timestamp(c.start)} --> ${timestamp(c.end)}\n${c.text}\n`).join('\n')}`,
  )
  const date = new Date().toLocaleDateString('en-CA') // YYYY-MM-DD, local
  const seconds = at(end).toFixed(0)
  writeFileSync(
    `${OUT}/demo-transcript.md`,
    [
      '# Demo transcript',
      '',
      `What [the demo video](demo.mp4) shows, caption by caption. Recorded on ${date} on the deployed site,`,
      `${SITE}, by \`web/demo/record.ts\`. The video is ${seconds} s long; the agent's run is sped up`,
      `${factor.toFixed(1)}× (the spinner keeps the real seconds). ` +
        (DRY_RUN ? 'Dry run: the stored answer stood in for a live one.' : 'The question was asked live, without an access key.'),
      '',
      `**Question:** ${QUESTION}`,
      '',
      `**Usage line:** ${usage}`,
      '',
      '| Time | Caption |',
      '|---|---|',
      ...shown.map((c) => `| ${timestamp(c.start).slice(3, 8)} | ${c.text.replaceAll('|', '\\|')} |`),
      '',
    ].join('\n'),
  )
}

async function main(): Promise<void> {
  console.log(`Warming up ${API} …`)
  const stored = await warmUp()
  console.log(`Recording ${SITE} ${DRY_RUN ? '(dry run: the stored answer, no model call)' : '(one live question)'} …`)
  const { raw, cues, cut, usage } = await record(stored)
  console.log(`Encoding …`)
  encode(raw, cues, cut, usage)
  for (const name of ['demo.mp4', 'demo.gif', 'demo.vtt', 'demo-transcript.md']) {
    const path = `${OUT}/${name}`
    console.log(`  ${relative(process.cwd(), path)}  ${(statSync(path).size / 1e6).toFixed(2)} MB`)
  }
  console.log(`Usage: ${usage}`)
}

await main()
