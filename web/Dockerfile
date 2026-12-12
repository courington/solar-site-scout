# The static site on Railway (SPEC.md, Deployment and Spend Control): Vite builds it, Caddy serves it.
# The VITE_ variables are build arguments, because Vite bakes them into the bundle. They're public by design:
# the backend's URL, a URL-restricted Mapbox token and the Logfire project's URL. Railway passes a service
# variable to a build argument of the same name.

FROM node:26-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG VITE_API_URL
ARG VITE_MAPBOX_TOKEN
ARG VITE_LOGFIRE_URL
RUN test -n "$VITE_API_URL" || (echo "VITE_API_URL must be set: the Modal backend's URL" >&2; exit 1)
RUN npm run build

FROM caddy:2-alpine
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
