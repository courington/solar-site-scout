# Deploying the frontend to Railway

The page is a static Vite build that Caddy serves from a container (`web/Dockerfile`, `web/Caddyfile`,
`web/railway.json`). Railway builds it from `main` on every push that touches `web/`. The backend stays on Modal
(`make deploy`); the page calls it across origins, so the backend must list the Railway origin.

## One-time setup (owner)

1. **Railway service.** New project → Deploy from GitHub repo → `courington/solar-site-scout`.
   - Settings → Source: **Root directory** `/web`, branch `main`. Railway then reads `web/railway.json`, which
     selects the Dockerfile.
   - Settings → Networking: **Generate domain** (or add a custom one). This is the site's origin, for example
     `https://sitescout-production.up.railway.app`.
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
   `make deploy`. Without it the browser refuses the backend's answers, and the page shows "The sitescout server
   could not be reached."

## Checking a deploy

- The page loads with the map, and the example buttons appear (that's `/examples` answering across origins).
- An example opens at once, labelled "Example answer (cached)", with the map filled.
- The browser console has no CORS or Mapbox errors.
- Opening the same page from another origin (or with the token on localhost) shows the map's "token was refused"
  note: the URL restriction works.

## What the container does

- **Build:** `npm ci`, then `npm run build` (type-check and Vite) with the `VITE_` build arguments.
- **Serve:** Caddy on Railway's `PORT`. Hashed assets under `/assets/` are cached for a year; the page itself is
  revalidated on every load, so a new deploy shows at once. Any other path serves `index.html`.
- **Headers:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, a strict referrer policy, and no
  camera, microphone or location.
