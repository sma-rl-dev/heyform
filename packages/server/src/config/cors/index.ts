import { APP_HOMEPAGE_URL, CORS_ALLOWED_ORIGINS } from '@environments'

type CorsOriginCallback = (err: Error | null, allow?: boolean) => void

export function normalizeCorsOrigin(origin?: string): string | undefined {
  const value = origin?.trim()

  if (!value) {
    return
  }

  try {
    return new URL(value).origin
  } catch (_) {
    return
  }
}

export function normalizeCorsAllowedOrigins(origins: string[]): string[] {
  return Array.from(new Set(origins.map(normalizeCorsOrigin).filter(Boolean) as string[]))
}

// Browser MCP verification reaches the app as http://host.docker.internal:<port>
// while APP_HOMEPAGE_URL stays http://localhost:<port>. Same-origin policy treats
// those as different origins, so always allow the docker-desktop host alias on
// the app's own port alongside the configured origins.

export function isCorsOriginAllowed(
  origin: string | undefined,
  allowedOrigins = CORS_ALLOWED_ORIGINS
): boolean {
  const requestOrigin = normalizeCorsOrigin(origin)

  if (!requestOrigin) {
    return false
  }

  if (normalizeCorsAllowedOrigins(allowedOrigins).includes(requestOrigin)) {
    return true
  }

  try {
    const appPort = new URL(APP_HOMEPAGE_URL).port

    if (appPort && requestOrigin === `http://host.docker.internal:${appPort}`) {
      return true
    }
  } catch (_) {}

  return false
}

export function createCorsOriginChecker(allowedOrigins = CORS_ALLOWED_ORIGINS) {
  const normalizedAllowedOrigins = new Set(normalizeCorsAllowedOrigins(allowedOrigins))

  try {
    const appPort = new URL(APP_HOMEPAGE_URL).port

    if (appPort) {
      normalizedAllowedOrigins.add(`http://host.docker.internal:${appPort}`)
    }
  } catch (_) {}

  return (origin: string | undefined, callback: CorsOriginCallback): void => {
    const requestOrigin = normalizeCorsOrigin(origin)

    callback(null, requestOrigin ? normalizedAllowedOrigins.has(requestOrigin) : false)
  }
}

export const corsOrigin = createCorsOriginChecker()
