import {useMemo, useState} from "react"
import {Activity, ArrowRight, ArrowUpRight, BarChart3, CircleAlert, Clock3, Globe2, HeartPulse, Radio, ShieldCheck} from "lucide-react"
import {Link} from "react-router-dom"
import {ms, pct, time, type Check, type Component, type PublicEpisode} from "./api"
import {Empty, LatencyChart, Modal, SelectLabel, Status, Timeline} from "./ui"

const targetIcons = [Globe2, ShieldCheck, Activity, Radio]

function roundPct(n: number, denominator: number) {
  return denominator ? 100 * n / denominator : null
}
function sampleMetrics(checks: Check[]) {
  const known = checks.filter(check => check.outcome !== "unknown")
  const latencies = known.flatMap(check => check.latency_ms == null ? [] : [check.latency_ms]).sort((a, b) => a - b)
  const p95 = latencies.length ? latencies[Math.ceil(latencies.length * .95) - 1] : null
  return {
    availability: roundPct(known.filter(check => check.outcome !== "fail").length, known.length),
    coverage: roundPct(known.length, checks.length),
    p95,
  }
}
function windowChecks(component: Component | undefined, count: number, sampled?: string): Check[] {
  const checks = component?.checks ?? []
  if (!sampled || !component?.interval_s || !checks.length) return checks.slice(0, count)
  const index = new Map(checks.map(check => [Date.parse(check.scheduled_at), check]))
  const step = component.interval_s * 1000
  const latest = Date.parse(checks[0].scheduled_at)
  const earliest = Date.parse(checks[checks.length - 1].scheduled_at)
  const extra = Math.max(0, Math.floor((Date.parse(sampled) - latest - 15_000) / step))
  const end = latest + extra * step
  const slots: Check[] = []
  for (let slot = end; slot >= earliest && slots.length < count; slot -= step) {
    slots.push(index.get(slot) ?? {
      scheduled_at: new Date(slot).toISOString(), outcome: "unknown", reason: "observation_missing",
      latency_ms: null, status_code: null,
    })
  }
  return slots
}
export function componentLink(index: number) {
  return "/demo/monitors/" + index
}

export function PublicOverview({components, incidents, observed, mode, sampled}: {
  components: Component[]; incidents: PublicEpisode[]; observed: string | null; sampled?: string; mode: "replay" | "live"
}) {
  const [selected, setSelected] = useState(0)
  const [range, setRange] = useState(60)
  const target = components[selected] ?? components[0]
  const allChecks = components.flatMap(component => windowChecks(component, range, sampled))
  const metrics = sampleMetrics(allChecks)
  const current = incidents.filter(item => !item.resolved_at).length
  const operating = components.filter(item => item.status === "healthy").length
  const points = useMemo(() => [...windowChecks(target, range, sampled)].reverse().map(check => ({
    at: check.scheduled_at, value: check.latency_ms,
  })), [target, range, sampled])
  return <>
    <header className="page-header"><div><h1>Overview</h1>
      <p>Track service health, response times, and incident activity.</p></div>
            {["replay", "public"].includes(import.meta.env.VITE_APP_MODE) ?
        <Link to="/status/pulse-demo" className="button primary">View status page <ArrowUpRight size={16}/></Link> :
        <Link to="/workspace" className="button primary">Open workspace <ArrowUpRight size={16}/></Link>}
    </header>
    <div className="snapshot-bar"><span><span className={"pulse-dot " + (mode === "live" ? "live" : "")}/>{mode === "replay" ? "Synthetic replay" : "Live controlled demo"}</span>
      <span className="snapshot-date"><Clock3 size={14}/> Last observation {time(observed)}</span></div>
    <section className="metric-grid" aria-label="Monitoring summary">
      <Metric label="Observed availability" value={pct(metrics.availability)} icon={HeartPulse} detail="Successful qualified checks" tone="green"/>
      <Metric label="Monitoring coverage" value={pct(metrics.coverage)} icon={ShieldCheck} detail="Known outcomes in this window" tone="cobalt"/>
      <Metric label="P95 response time" value={ms(metrics.p95)} icon={BarChart3} detail="Across recorded HTTP responses" tone="purple"/>
      <Metric label="Open incidents" value={String(current)} icon={CircleAlert} detail={current ? "Awaiting sustained recovery" : incidents.length + " recent incident" + (incidents.length === 1 ? "" : "s")} tone={current ? "red" : "muted"}/>
    </section>
    <section className="overview-grid">
      <article className="panel chart-panel">
        <div className="panel-head"><div><h2>Response time</h2><p>Time to response headers</p></div>
          <div className="chart-controls">
            <SelectLabel name="Chart monitor"><select value={Math.min(selected, Math.max(components.length - 1, 0))}
              onChange={event => setSelected(Number(event.target.value))}>{components.map((item, index) => <option key={item.name} value={index}>{item.name}</option>)}</select></SelectLabel>
            <SelectLabel name="Chart range"><select value={range} onChange={event => setRange(Number(event.target.value))}><option value={30}>30 checks</option><option value={60}>60 checks</option></select></SelectLabel>
          </div></div>
        <LatencyChart data={points} label={target ? target.name + " response latency" : undefined}/>
        <div className="chart-footer"><span><i/> HTTP latency</span><span>Gaps indicate missing observations</span></div>
      </article>
      <article className="panel services-panel">
        <div className="panel-head"><div><h2>Service health</h2><p>{operating} of {components.length} operational</p></div><Activity size={17} className="muted"/></div>
        <div className="service-list">{components.length ? components.map((component, index) => {
          const Icon = targetIcons[index % targetIcons.length]
          return <Link to={componentLink(index)} key={component.name} className="service-row">
            <span className="service-icon"><Icon size={18}/></span>
            <span className="service-label"><strong>{component.name}</strong><span>HTTP monitor</span></span>
            <Status value={component.status}/>
          </Link>
        }) : <Empty title="No published monitors"/>}</div>
        <Link className="panel-link" to="/demo/monitors">View all monitors <ArrowRight size={15}/></Link>
      </article>
    </section>
    <section className="panel">
      <div className="panel-head"><div><h2>Recent incidents</h2><p>Outage confirmations and recovery evidence</p></div><Link className="text-link" to="/demo/incidents">Incident history <ArrowUpRight size={15}/></Link></div>
      <IncidentPreview incidents={incidents} compact/>
    </section>
  </>
}

export function Metric({label, value, detail, icon: Icon, tone = "muted"}: {
  label: string; value: string; detail: string; icon: typeof Activity; tone?: string
}) {
  return <article className="panel metric"><div className="metric-heading"><span>{label}</span><span className={"metric-icon tone-" + tone}><Icon size={16}/></span></div>
    <strong>{value}</strong><div className="metric-detail">{detail}</div></article>
}
export function IncidentPreview({incidents, compact = false}: {incidents: PublicEpisode[]; compact?: boolean}) {
  if (!incidents.length) return <Empty title="No recorded incidents" detail="Confirmed outages will appear here."/>
  return <div className="incidents">{incidents.map(incident =>
    <div className="incident-row" key={incident.opened_at + incident.name}>
      <span className="incident-icon"><CircleAlert size={18}/></span>
      <div className="incident-name"><strong>{incident.name} outage</strong><p>{time(incident.opened_at)} · {incident.severity}</p></div>
      <Status value={incident.resolved_at ? "resolved" : "open"}/>
      {incident.timeline && <Modal title={incident.name + " incident"} trigger={<span className="modal-link">Timeline <ArrowUpRight size={14}/></span>}>
        {() => <div className="modal-body"><p className="muted">First failing observation {time(incident.first_failure_at)}</p><Timeline events={incident.timeline ?? []}/></div>}
      </Modal>}
      {!compact && incident.resolved_at && <span className="muted mono">Resolved {time(incident.resolved_at)}</span>}
    </div>)}</div>
}
export function CheckTable({checks}: {checks: Check[]}) {
  if (!checks.length) return <Empty title="No checks recorded" detail="The independent worker will populate this history when checks are due."/>
  return <div className="table-wrap"><table><thead><tr><th>Scheduled check</th><th>Outcome</th><th>HTTP</th><th>Latency</th><th>Evidence</th></tr></thead>
    <tbody>{checks.map(check => <tr key={check.scheduled_at}><td>{time(check.scheduled_at)}</td>
    <td><Status value={check.outcome}/></td><td className="mono">{check.status_code ?? "—"}</td>
    <td className="mono">{ms(check.latency_ms)}</td><td className="muted">{check.reason.replaceAll("_", " ")}</td></tr>)}</tbody></table></div>
}
