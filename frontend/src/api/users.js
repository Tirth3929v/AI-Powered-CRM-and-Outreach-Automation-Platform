/**
 * Users & Roles API client (FE-30).
 *
 *   GET /users -> list of team members (array, or { items: [] })
 *
 * /users is not in contracts/openapi.yaml yet, so this follows the same mock /
 * fallback pattern as the Error Center:
 *
 *  - VITE_USE_MOCKS=true: sample data is served and NO request is made.
 *  - Otherwise the endpoint is tried once. When the backend is not there
 *    (network error, HTTP 404, 501, 502, 503, 504) the sample data is used.
 *    Other errors (401, 403, 500) are not hidden and are passed on.
 */
import { apiClient } from './client'
import { MOCK_USERS } from '../mocks/sampleUsers'

const mocksEnabled = () => import.meta.env.VITE_USE_MOCKS === 'true'

const UNAVAILABLE_STATUSES = new Set([404, 501, 502, 503, 504])

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/** Only "backend not there" errors fall back to sample data; auth and server errors still surface. */
export function isBackendUnavailable(err) {
  return err?.code === 'NETWORK_ERROR' || UNAVAILABLE_STATUSES.has(err?.status)
}

async function loadUsers() {
  if (!mocksEnabled()) {
    try {
      const data = await apiClient('/users')
      const items = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []
      return { items, usedMock: false }
    } catch (err) {
      if (!isBackendUnavailable(err)) throw err
    }
  }
  await sleep(200)
  return { items: MOCK_USERS.map((user) => ({ ...user })), usedMock: true }
}

// Concurrent loads (e.g. React StrictMode mounting twice) share one request.
let pendingLoad = null

/** @returns {Promise<{items: Array, usedMock: boolean}>} */
export function listUsers() {
  if (!pendingLoad) {
    pendingLoad = loadUsers().finally(() => {
      pendingLoad = null
    })
  }
  return pendingLoad
}
