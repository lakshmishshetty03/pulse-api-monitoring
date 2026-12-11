export type Page<T> = {items: T[]; next_cursor: string | null}
export type User = {id: string; display_name: string; email: string}
export type Workspace = {id: string; name: string; role: "owner" | "admin" | "viewer"}
export type Project = {id: string; name: string}
export type Check = {scheduled_at: string; latency_ms: number | null; outcome: string; status_code: number | null; reason: string}
export type Monitor = {
  id: string; name: string; target_key: string; status: string; interval_s: number
  project_id: string; config_version: number; timeout_ms: number; method: string
  slow_ms: number | null; expected_codes: number[]; latest_latency_ms: number | null
  last_evaluated_slot: string | null; fail_threshold: number; recover_threshold: number
  assertion: {kind: string; key: string | null; value: string | boolean | number | null} | null
  headers: Record<string, string>
}
export type Incident = {
  id: string; monitor_id: string; monitor_name?: string; severity: string; opened_at: string
  first_failure_at: string; first_recovery_at: string | null; resolved_at: string | null
  resolution_reason: string | null; acknowledged_at: string | null
}
export type Event = {kind: string; occurred_at: string; details: Record<string, string | number>}
export type Component = {name: string; status: string; last_observed_at: string | null; latency_ms?: number | null; interval_s?: number; checks?: Check[]}
export type PublicEpisode = Pick<Incident, "severity" | "opened_at" | "first_failure_at" | "first_recovery_at" | "resolved_at" | "resolution_reason"> & {name: string; timeline?: Event[]}
export type PublicStatus = {title: string; description: string; accent: string; observed_at: string | null; sampled_at?: string; components: Component[]; incidents: PublicEpisode[]}
export type Dashboard = {counts: Record<string, number>; monitors: Monitor[]; recent_incidents: Incident[]; revision: number; observed_at: string; worker: {seen_at: string; canary_ok: boolean} | null}
export type Summary = {
  availability: number | null; coverage: number | null; p50_ms: number | null; p95_ms: number | null; p99_ms: number | null
  average_ms: number | null; unknown_s: number; excluded_s: number; down_s: number; error_rate: number | null
}
export type Analytics = {summary: Summary; buckets: (Summary & {start: string; end: string})[]}

export const staticOnly = import.meta.env.VITE_APP_MODE === "replay"

export class ApiError extends Error {
  constructor(public status: number, public code: string) {
    super(code.replaceAll("_", " "))
  }
}

function csrf() {
  return document.cookie.split("; ").find(cookie => cookie.startsWith("pulse_csrf="))?.slice(11) ?? ""
}

let refreshRequest: Promise<boolean> | null = null
async function refresh(knownToken: string) {
  if (csrf() && csrf() !== knownToken) return true
  const rotate = async () => {
    if (csrf() && csrf() !== knownToken) return true
    return (await fetch("/api/v1/auth/refresh", {method: "POST", headers: {"X-CSRF-Token": csrf()}})).ok
  }
  refreshRequest ??= (async () => navigator.locks ? await navigator.locks.request("pulse-refresh", rotate) : await rotate())()
    .finally(() => {refreshRequest = null})
  return refreshRequest
}

export async function api<T>(route: string, method = "GET", body?: unknown, retry = true): Promise<T> {
  const token = csrf()
  const headers = new Headers({Accept: "application/json"})
  if (body !== undefined) headers.set("Content-Type", "application/json")
  if (method !== "GET") headers.set("X-CSRF-Token", token)
  const response = await fetch("/api/v1" + route, {method, headers,
    body: body === undefined ? undefined : JSON.stringify(body)})
  if (response.status === 401 && token && retry && !route.startsWith("/auth/") && await refresh(token)) {
    return api<T>(route, method, body, false)
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}))
    throw new ApiError(response.status, problem.code ?? "request_failed")
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

export const workspacePath = (id: string) => "/workspaces/" + id
export const time = (value: string | null | undefined) => value ? new Date(value).toLocaleString([], {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
}) : "—"
export const shortTime = (value: string) => new Date(value).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})
export const pct = (value: number | null) => value === null ? "—" : value.toFixed(2) + "%"
export const ms = (value: number | null | undefined) => value == null ? "—" : Math.round(value) + " ms"
