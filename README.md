# sitescout

An AI agent that screens Colorado land for utility-scale solar. Ask a question in plain English ("flat, unforested land within 10 km of existing development in eastern Colorado") and get a ranked list of ~10 km grid cells on a map, each with the numbers that put it there and a short explanation.

A Pydantic AI agent turns the question into explicit constraints, calls typed tools over a Colorado extract of ESA Φ-lab's [Major TOM](https://huggingface.co/Major-TOM) datasets (Copernicus DEM, VIIRS nighttime light, Sentinel-2, SigLIP embeddings), and returns a structured answer. Every number comes from a tool, never from the model, and an output validator re-checks each one against the store.

> **Screening only.** sitescout is a first-pass desk-screening aid. It never says a site is buildable, permitted or connectable.

## Status

Pre-build. The design is in [`SPEC.md`](SPEC.md) (draft, not yet approved). Next step is Task 1: a probe of the Major TOM datasets that answers the spec's open questions on grid ids, range reads, file formats and licenses before any agent code is written.

## What it's built to show

- Typed tool use with Pydantic models at every boundary
- Retrieval over precomputed image embeddings
- A scored eval suite (`pydantic-evals`) that gates merges in CI
- Logfire tracing of every tool call and LLM span
- An enforced per-query cost and latency budget
- A full-stack build: offline extraction → DuckDB/Parquet store → FastAPI on Modal → Vue + Mapbox UI
