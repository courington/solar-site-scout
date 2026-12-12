// What the page says when a live question fails (SPEC.md, Frontend Behavior and API Contract).
// The backend's message comes first; this adds what to do next. The examples never cost anything and
// never count against a limit, so every refusal points to them.

import type { ApiError } from './api'
import { wait } from './format'

export interface ErrorNotice {
  title: string
  message: string // the backend's own message, or the client's for a server that couldn't be reached
  next: string | null // what to do now
}

const EXAMPLES = 'The example answers still open, at no cost.'

/** The notice for a failed question. `hasKey` is whether an access key is set in this tab. */
export function errorNotice(error: ApiError, hasKey: boolean): ErrorNotice {
  const message = error.message
  const after = error.retryAfterS === null ? null : wait(error.retryAfterS)
  switch (error.code) {
    case 'rate_limited':
      return {
        title: 'Hourly limit reached',
        message,
        next: [
          after ? `You can ask again in ${after}.` : 'You can ask again within the hour.',
          hasKey ? null : 'An access key raises the limit.',
          EXAMPLES,
        ]
          .filter(Boolean)
          .join(' '),
      }
    case 'daily_cap_reached':
      return {
        title: "Today's spending cap is reached",
        message,
        next: `${after ? `Live questions resume in ${after}, at midnight UTC.` : 'Live questions resume at midnight UTC.'} ${EXAMPLES}`,
      }
    case 'limits_unavailable':
      return { title: 'Live questions are paused', message, next: EXAMPLES }
    case 'invalid_access_key':
      return {
        title: 'Access key not accepted',
        message,
        next: 'Check the key, or clear it to ask without one.',
      }
    case 'budget_exceeded':
      return {
        title: 'The question stopped at a cap',
        message,
        next: 'A narrower area or fewer constraints usually fits. The steps it took are below.',
      }
    case 'provider_error':
    case 'model_error':
      return { title: 'No answer this time', message, next: EXAMPLES }
    default:
      if (error.status === 0) return { title: 'No connection', message, next: 'Check the connection and try again.' }
      if (error.status === 422) return { title: 'Question not accepted', message, next: null }
      return { title: 'Something went wrong', message, next: EXAMPLES }
  }
}
