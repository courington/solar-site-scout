// The link from an answer to its Logfire trace (SPEC.md, Observability). The project URL is a build
// setting, VITE_LOGFIRE_URL. Logfire projects are private, so the link opens only for the project's members.

const TRACE_ID = /^[0-9a-f]{32}$/

/** The Logfire view of one trace, or null without a project URL or a well-formed trace id. */
export function traceUrl(projectUrl: string | undefined, traceId: string | null): string | null {
  const base = projectUrl?.trim().replace(/\/+$/, '')
  if (!base || traceId === null || !TRACE_ID.test(traceId)) return null
  let url: URL
  try {
    url = new URL(base)
  } catch {
    return null
  }
  if (url.protocol !== 'https:') return null
  url.searchParams.set('q', `trace_id='${traceId}'`)
  return url.toString()
}
