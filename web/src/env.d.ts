interface ImportMetaEnv {
  readonly VITE_API_URL?: string // the backend's base URL; empty or unset means the page's own origin
  readonly VITE_MAPBOX_TOKEN?: string // a URL-restricted public token (Task 23)
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
