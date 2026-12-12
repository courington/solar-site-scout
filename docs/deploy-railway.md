# Deploying the frontend to Railway

The page is a static Vite build that Caddy serves from a container (`web/Dockerfile`, `web/Caddyfile`). Railway
builds it from `main` on every push that touches `web/`. The service's settings live in Railway's dashboard, not in
the repo: Railway has deprecated `railway.json` (Config as Code), and a new service can't opt in to it. Its
replacement, Infrastructure as Code (`.railway/railway.ts`), is applied with the Railway CLI, which this project
doesn't use. The backend stays on Modal
(`make deploy`); the page calls it across origins, so the backend must list the Railway origin.

## One-time setup (owner)

1. **Railway service.** New project → Deploy from GitHub repo → `courington/solar-site-scout`. In the service's
   Settings:

   | Setting | Value | Why |
   |---|---|---|
   | Source → Root Directory | `/web` | Railway then finds `web/Dockerfile` and builds with it instead of Railpack |
   | Source → Branch | `main` | |
   | Source → Wait for CI | on | a push deploys only after CI, e2e tests included, has passed |
   | Build → Watch Paths | `/web/**` | patterns are from the repo root even with a root directory; backend changes don't rebuild the page |
   | Deploy → Healthcheck Path | `/` | |
   | Networking → Generate Domain | target port `8080` | the site's origin: `https://solar-site-scout-production.up.railway.app` |

   Don't add the variables Railway suggests from the repo's `.env.example` files: they're the backend's, and some
   are secrets. The builder may still read "Railpack" in Settings; the build log says "Using detected Dockerfile!" when the root
   directory is right.
2. **Mapbox token.** In Mapbox, create a public token with only the default public scopes, restricted by URL to
   that origin. A token restricted to the deployed domain doesn't work on localhost, so keep the local one in
   `web/.env.local`.
3. **Railway variables** (Variables tab). Railway passes each to the Docker build argument of the same name. All
   three end up in the public bundle, so none may be a secret.

   | Variable | Value |
   |---|---|
   | `VITE_API_URL` | `https://courington--sitescout.us-east.modal.run` (the build stops without it) |
   | `VITE_MAPBOX_TOKEN` | the URL-restricted token from step 2 |
   | `VITE_LOGFIRE_URL` | optional: the Logfire project's URL, for the trace link on keyed answers |

4. **CORS on the backend.** Put the origin from step 1 in `CORS_ORIGINS` in `api/deploy/modal_app.py`, then
   `make deploy`. A container started before the deploy can keep serving the old version while requests keep it
   warm: check `modal container list` and stop any that started before the deploy with
   `modal container stop --yes <id>`. Without the origin the browser refuses the backend's answers, and the page shows "The sitescout server
   could not be reached."

## Checking a deploy

- The page loads with the map, and the example buttons appear (that's `/examples` answering across origins).
- An example opens at once, labelled "Example answer (cached)", with the map filled.
- The browser console has no CORS or Mapbox errors.
- The URL restriction works: a vector tile, for example
  `https://api.mapbox.com/v4/mapbox.mapbox-streets-v8/0/0/0.mvt?access_token=…`, answers 403 with another
  `Referer` and 200 with the site's. Check a tile rather than the style URL, which Mapbox may answer from its cache.

## What the container does

- **Build:** `npm ci`, then `npm run build` (type-check and Vite) with the `VITE_` build arguments.
- **Serve:** Caddy on Railway's `PORT`. Hashed assets under `/assets/` are cached for a year; the page itself is
  revalidated on every load, so a new deploy shows at once. Any other path serves `index.html`.
- **Headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, a strict referrer policy, and no
  camera, microphone or location.
