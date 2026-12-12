# Demo transcript

What [the demo video](demo.mp4) shows, caption by caption. Recorded on 2026-12-11 on the deployed site,
https://solar-site-scout-production.up.railway.app, by `web/demo/record.ts`. The video is 53 s long; the agent's run is sped up
2.8× (the spinner keeps the real seconds). The question was asked live, without an access key.

**Question:** Find flat, unforested land within 10 km of existing development in eastern Colorado that could suit utility-scale solar

**Usage line:** $0.0026 · 9.4 s · Haiku 5.5

| Time | Caption |
|---|---|
| 00:00 | sitescout screens Colorado for utility-scale solar candidates, one ~10 km cell at a time. |
| 00:04 | Ask in plain English. |
| 00:09 | A Pydantic AI agent answers with typed tools over a local store of Major TOM data. |
| 00:12 | The agent picks the area, filters on slope, vegetation and nearby development, then ranks. (Sped up.) |
| 00:16 | First, how the question was read: the area, each constraint, and what was not evaluated. |
| 00:21 | Candidates on the map and in the list, ranked by a relative score. It isn’t a probability. |
| 00:27 | The top cell’s evidence card: terrain, nighttime light, vegetation and the terms of its score. |
| 00:36 | The steps: each tool the agent called and how many cells it kept. |
| 00:43 | The usage line: what this question cost, how long it took, and the model. |
| 00:48 | Screening only: not an engineering, permitting or interconnection assessment. |
