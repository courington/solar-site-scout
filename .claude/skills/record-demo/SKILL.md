---
name: record-demo
description: Record the README demo video of sitescout's happy path on the deployed site with Playwright, with captions drawn into the video, and write docs/demo.mp4, docs/demo.gif, docs/demo.vtt and docs/demo-transcript.md. Use when asked to record, re-record or refresh the demo video, GIF or screen recording, or after a UI change that makes the committed demo out of date.
---

# Record the demo

`web/demo/record.ts` drives the deployed site in headless Chromium and records it with Playwright. The video follows SPEC.md's README and Demo section:

1. Type the flagship question.
2. The agent runs. This part is sped up to about 3 s, and the spinner still shows the real seconds.
3. Show the interpretation, then the candidates on the map and in the list (hovering a row highlights its cell).
4. Open the top cell's evidence card.
5. Open the steps list.
6. Show the usage line and the caveat.

A caption bar and a pointer are drawn into the page, so they're burned into the video: a headless recording has no cursor. The same captions, with their timings, go to `docs/demo.vtt` and `docs/demo-transcript.md`.

## Before recording

- **A live take costs money, so ask the owner first.** Each take asks one live question: about $0.003 of model spend, counted toward the visitors' hourly limit (5 per address) and the daily cap. Say how many takes you expect to need.
- **Rehearse for free first** with `DEMO_DRY_RUN=1`. The browser answers `/scout` itself with the stored flagship example, so the model is never called. The files go to `web/test-results/demo/out/`, which is git-ignored. Use it after any change to the script or the UI.
- **Prerequisites:**
  - ffmpeg with libx264 (`brew install ffmpeg`). This is a dev-machine tool, not a project dependency.
  - Playwright's Chromium (`cd web && npx playwright install --only-shell chromium`).
  - `web/node_modules` (`npm ci` in `web/`).
- **The site must be the one you mean to show.** The script records `DEMO_SITE_URL`, which defaults to the Railway site. The Mapbox token is restricted to that domain, so the map won't draw elsewhere. A UI change has to be deployed before a take shows it.

## Steps

1. Rehearse:

   ```bash
   cd web && DEMO_DRY_RUN=1 npm run demo
   ```

2. Review the rehearsal. Don't trust the exit code alone:
   - Read `web/test-results/demo/out/demo-transcript.md`.
   - Make a contact sheet and look at it:

     ```bash
     ffmpeg -v error -i web/test-results/demo/out/demo.mp4 -vf "fps=1/4,scale=640:-1,tile=3x4" -frames:v 1 <scratch>/sheet.png
     ```

   - Check each caption against what's on screen, check that no caption hides what it describes, and check that the evidence card, the open steps and the usage line all appear.
3. With the owner's go-ahead, record the take with `make demo` (or `cd web && npm run demo`). It writes the four files to `docs/`.
4. Review the take the same way. Also check:
   - the usage line in the transcript is a live run's, not "Stored run"
   - the GIF is under about 10 MB (`ls -l docs/demo.gif`)
   - the video is about a minute long

   If the question was refused (rate limit or daily cap), the script stops with the site's message and writes nothing.
5. Commit the four `docs/demo*` files together with any script change.

## Rules

- **Captions follow the spec's wording rules:**
  - Never call a cell buildable, permitted, connectable, engineering-grade, or "suitable" without "candidate".
  - Never present nighttime light as grid capacity or load.
  - Never call a score a probability.
  - Captions state no numbers, because a live run's numbers change. The page shows the numbers.
- **The video shows per-cell values.** Committing it is the owner's decision of 2026-12-11 under Open Question 3 (SPEC.md). Don't extend that decision to other derived files.
- **The README shows `docs/demo.gif` inline and links to `docs/demo.mp4` and the transcript.** GitHub plays an mp4 inline only when it's uploaded as an attachment, not when it's committed.
- **Change the flow in `record()` and the caption text beside it.** If you change what the video shows, update SPEC.md's README and Demo section in the same change.
