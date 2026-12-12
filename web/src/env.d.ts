interface ImportMetaEnv {
  readonly VITE_API_URL?: string // the backend's base URL; empty or unset means the page's own origin
  readonly VITE_MAPBOX_TOKEN?: string // a URL-restricted public token (Task 23)
  readonly VITE_LOGFIRE_URL?: string // the Logfire project's URL, for the trace link (Task 25)
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
