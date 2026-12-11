import type {Check, PublicStatus} from "./api"

const end = Date.UTC(2026, 11, 10, 11, 46)
const iso = (minutesBefore: number) => new Date(end - minutesBefore * 60_000).toISOString()

const components = [
  {name: "Gateway API", status: "healthy", latency_ms: 128, interval_s: 60},
  {name: "Authentication", status: "healthy", latency_ms: 86, interval_s: 60},
  {name: "Payments API", status: "healthy", latency_ms: 194, interval_s: 60},
  {name: "Events ingest", status: "degraded", latency_ms: 341, interval_s: 60},
]

function checks(index: number): Check[] {
  return Array.from({length: 60}, (_, minute) => {
    const missing = index === 0 && minute >= 41 && minute <= 42
    const failed = index === 0 && minute >= 13 && minute <= 15
    const slow = index === 3 && minute < 12
    const base = components[index].latency_ms
    const noise = Math.sin(minute * 1.67 + index) * 15 + Math.cos(minute * .47) * 12
    const spike = index === 0 && minute > 15 && minute < 22 ? (22 - minute) * 14 : 0
    return {
      scheduled_at: iso(minute),
      latency_ms: missing ? null : failed ? 39 + minute : Math.max(35, Math.round(base + noise + spike)),
      outcome: missing ? "unknown" : failed ? "fail" : slow ? "slow" : "pass",
      status_code: missing ? null : failed ? 503 : 200,
      reason: missing ? "observation_missing" : failed ? "unexpected_status" :
        slow ? "latency_threshold" : "expected_response",
    }
  })
}

export const replay: PublicStatus = {
  title: "Pulse service status",
  description: "Service health and incident history for the controlled Pulse demonstration.",
  accent: "cobalt",
  observed_at: iso(0),
  components: components.map((row, index) => ({...row, last_observed_at: iso(0), checks: checks(index)})),
  incidents: [{
    name: "Gateway API", severity: "major", opened_at: iso(14), first_failure_at: iso(15),
    first_recovery_at: iso(12), resolved_at: iso(11), resolution_reason: "recovered",
    timeline: [
      {kind: "opened", occurred_at: iso(14), details: {failures: 2, failure_threshold: 2, reason: "unexpected_status", config_version: 1}},
      {kind: "recovery_started", occurred_at: iso(12), details: {successes: 1, recovery_threshold: 2}},
      {kind: "recovered", occurred_at: iso(11), details: {successes: 2, recovery_threshold: 2, reason: "expected_response"}},
    ],
  }],
}
