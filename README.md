# solar-site-scout

**An AI agent that does first-pass desk screening for utility-scale solar in Colorado.** Ask a question in plain English and get back a ranked list of candidate areas on a map, each with the numbers that put it there and a short explanation.

> **Screening only.** This is a first-pass desk-screening aid. It never says a site is buildable, permitted or connectable, and it knows nothing about grid capacity, land ownership or permitting.

**Status: pre-build.** The design is approved, and the first implementation task, a probe of the source datasets, is under way. There's no code to run yet; see [Follow along or help](#follow-along-or-help).

---

## What it will do

You ask:

> *Find flat, unforested land within 10 km of existing development in eastern Colorado that could suit utility-scale solar.*

The agent:

1. **Shows how it read your question** before giving any results: the area, the slope limit, the distance to development, and anything it couldn't evaluate.
2. **Filters about 2,700 grid cells** covering Colorado, each about 10 km across, using typed tools: terrain, vegetation, distance to lit areas, and visual similarity to a known solar farm.
3. **Ranks up to 10 candidate cells** with a deterministic score and puts them on a map.
4. **Shows the evidence for each cell:** slope statistics, vegetation, distance to the nearest lit area, the imagery date, and two or three sentences of reasoning.
5. **Lists every tool call** it made, in order, with how many cells each one kept, so you can check the path from question to answer.

Every number in an answer comes from a tool, never from the language model. An output validator re-checks each number against the data before the answer is returned.

If you ask for something it can't do, such as interconnection capacity, land ownership or another state, it says so plainly and still answers the parts it can.

## How it works

```mermaid
flowchart LR
    HF["Major TOM datasets<br/>on Hugging Face"] -->|one-time extraction| Store["Colorado store<br/>Parquet + DuckDB"]
    Store --> Tools["Typed tools<br/>terrain · vegetation ·<br/>development · similarity · ranking"]
    Tools --> Agent["Pydantic AI agent<br/>+ output validator<br/>+ cost / latency caps"]
    Agent --> API["FastAPI on Modal"]
    API --> Web["Vue + Mapbox map"]
    Agent -.-> Evals["24-case eval suite<br/>in CI"]
    Agent -.-> Logfire["Logfire traces"]
```

- **Data:** a Colorado extract of four ESA Φ-lab [Major TOM](https://huggingface.co/Major-TOM) datasets, extracted once offline. Nothing touches Hugging Face when a question is asked.

  | Dataset | Used for |
  |---|---|
  | [Core-DEM](https://huggingface.co/datasets/Major-TOM/Core-DEM) (Copernicus DEM, 30 m) | Slope, aspect and elevation |
  | [Core-VIIRS-Nighttime-Light](https://huggingface.co/datasets/Major-TOM/Core-VIIRS-Nighttime-Light) | Distance to development, from lit areas |
  | [Core-S2L2A](https://huggingface.co/datasets/Major-TOM/Core-S2L2A) (Sentinel-2) | Vegetation (NDVI) |
  | [Core-S2RGB-SigLIP](https://huggingface.co/datasets/Major-TOM/Core-S2RGB-SigLIP) | "Find cells that look like this solar farm" |

- **Agent:** [Pydantic AI](https://ai.pydantic.dev/), with Pydantic models at every tool boundary. Tools pass sets of cells by reference, so the model never handles raw cell lists or does arithmetic.
- **Evals:** 24 questions with properties checked in code against the data, run in CI. The agent isn't deployed until it passes 22 of them.
- **Budget:** each question has hard limits on requests, tokens, cost and time. The public demo also has a daily spend cap.

## What this project is built to show

The engineering matters as much as the map:

- Typed tool use with Pydantic models at every boundary
- Retrieval over precomputed image embeddings
- A scored eval suite (`pydantic-evals`) that blocks merges when the score drops
- Tracing of every tool call and model request with Logfire
- A per-query cost and latency budget that's enforced, not just measured
- A full-stack build: offline extraction → DuckDB/Parquet store → FastAPI on Modal → Vue + Mapbox UI

## Roadmap

| Milestone | What it delivers |
|---|---|
| 1. Data probe *(in progress)* | Confirms how the four datasets join, how to read only Colorado's rows, the file formats, and the licenses |
| 2. Data store | Terrain, development, vegetation and similarity data for every Colorado cell, built reproducibly |
| 3. Agent and evals | The agent, its output validator, and the eval suite, with a default model chosen by score and cost |
| 4. API and demo | A public demo with cached example answers, rate limits and a spend cap |
| 5. Map UI | The question box, ranked cells on a map, evidence cards and the tool-call list |

Out of scope for V1: interconnection and transmission data, land ownership, zoning and permitting, protected areas, solar irradiance, and states other than Colorado. Several of these are candidates for later versions.

## Follow along or help

- **Read the design.** [`SPEC.md`](SPEC.md) is the full specification: data sources, tool and model contracts, the eval suite, budgets, limitations and open questions. The implementation plan and task list live in [`tasks/`](tasks/).
- **Watch the repo** for progress. Work happens on branches and lands through pull requests.
- **Open an issue** if you can help with one of the open questions, for example:
  - how CC BY-SA 4.0 applies to statistics derived from the Major TOM datasets, and to a public demo that serves them;
  - a good public source of Colorado utility-scale solar plant locations and in-service dates;
  - sensible screening thresholds for slope, vegetation or nighttime light.

### Running it locally (planned)

Not available yet. Once the first code lands, these are the planned commands (Python 3.12 with [uv](https://docs.astral.sh/uv/), Node for the frontend):

```bash
make install    # backend and frontend dependencies
make test       # all offline tests, no API keys needed
make dev        # backend on :8000, frontend on :5173
```

Building the data store (`make extract`) and running the live evals (`make evals`) will need a Hugging Face connection and a model provider key respectively. The spec's Commands section has the full list.

## Limitations to keep in mind

- **Cells are about 10 km across.** A good cell means part of it may be worth a closer look.
- **Nighttime light is a proxy for development.** It doesn't show transmission lines, substations or spare grid capacity.
- **Terrain comes from a 30 m surface model**, so trees and buildings count as terrain.
- **Each cell has one satellite image,** and its date varies from cell to cell. Snow, crops or later construction can change the picture.

## Data and licenses

The source datasets carry their own licenses (CC BY-SA 4.0 or CC BY 4.0, as tagged on each dataset card) and attribution requirements, which the spec lists in full. How share-alike applies to derived data is still an open question, so no extracted data is published in this repository yet.

This repository doesn't have a license yet.
