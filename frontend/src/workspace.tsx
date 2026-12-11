import {useEffect, useState, type FormEvent, type ReactNode} from "react"
import {useMutation, useQuery, useQueryClient} from "@tanstack/react-query"
import {Activity, ArrowLeft, ArrowRight, CircleAlert, Clock3, Pause, Play, Plus, Radio, ShieldCheck} from "lucide-react"
import {Link, Outlet, useOutletContext, useParams, useSearchParams} from "react-router-dom"
import {api, ms, pct, time, workspacePath, type Analytics, type Check, type Dashboard, type Event, type Incident, type Monitor, type Page, type Project, type User, type Workspace} from "./api"
import {CheckTable, Metric} from "./overview"
import {Empty, ErrorBox, LatencyChart, Loading, Modal, SelectLabel, Status, Timeline} from "./ui"

type Context = {workspace: Workspace; user: User; choose: (id: string) => void}
export const useWorkspace = () => useOutletContext<Context>()
export const canEdit = (workspace: Workspace) => workspace.role !== "viewer"

export function useTenant<T>(route: string, active = true) {
  const {workspace} = useWorkspace()
  return useQuery({queryKey: ["tenant", workspace.id, route], enabled: active,
    queryFn: () => api<T>(workspacePath(workspace.id) + route), refetchInterval: 15000})
}
export function useSubmit<T>(success?: (value: T) => void) {
  const {workspace} = useWorkspace()
  const cache = useQueryClient()
  return useMutation({
    mutationFn: ({route, method, body}: {route: string; method: string; body?: unknown}) =>
      api<T>(workspacePath(workspace.id) + route, method, body),
    onSuccess: result => {
      void cache.invalidateQueries({queryKey: ["tenant", workspace.id]})
      success?.(result)
    },
  })
}
export function Header({title, detail, actions, back}: {title: string; detail: string; actions?: ReactNode; back?: string}) {
  return <header className="page-header"><div>{back && <Link className="back-link" to={back}><ArrowLeft size={14}/> Back</Link>}
    <h1>{title}</h1><p>{detail}</p></div>{actions}</header>
}
export function FormButtons({close, working, label = "Save"}: {close?: () => void; working: boolean; label?: string}) {
  return <div className="form-actions">{close && <button type="button" className="button secondary" onClick={close}>Cancel</button>}
    <button className="button primary" disabled={working}>{working ? "Saving…" : label}</button></div>
}
export function formData(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return new FormData(event.currentTarget)
}

export function WorkspaceLayout({user}: {user: User}) {
  const cache = useQueryClient()
  const query = useQuery({queryKey: ["workspaces"], queryFn: () => api<Page<Workspace>>("/workspaces")})
  const [selected, choose] = useState("")
  const workspace = query.data?.items.find(row => row.id === selected) ?? query.data?.items[0]
  useEffect(() => {
    if (!workspace) return
    const stream = new EventSource("/api/v1" + workspacePath(workspace.id) + "/events")
    const invalidate = () => void cache.invalidateQueries({queryKey: ["tenant", workspace.id]})
    stream.addEventListener("revision", invalidate)
    return () => stream.close()
  }, [workspace?.id, cache])
  if (query.isPending) return <Loading/>
  if (query.isError) return <ErrorBox error={query.error} retry={() => void query.refetch()}/>
  if (!workspace) return <Empty title="No workspace membership"/>
  return <><div className="workspace-strip"><Radio size={15}/><SelectLabel name="Workspace">
    <select value={workspace.id} onChange={event => choose(event.target.value)}>
      {query.data.items.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></SelectLabel><span>{workspace.role}</span></div>
    <Outlet context={{workspace, user, choose} satisfies Context}/></>
}

function ProjectForm({close}: {close: () => void}) {
  const save = useSubmit<Project>(close)
  return <form className="form-stack" onSubmit={event => save.mutate({route: "/projects", method: "POST",
    body: {name: formData(event).get("name")}})}>
    <label>Project name<input name="name" required maxLength={100} autoFocus placeholder="Production APIs"/></label>
    {save.isError && <ErrorBox error={save.error}/>}<FormButtons working={save.isPending} label="Create project" close={close}/>
  </form>
}

function MonitorForm({monitor, close}: {monitor?: Monitor; close: () => void}) {
  const projects = useTenant<Page<Project>>("/projects")
  const targets = useQuery({queryKey: ["targets"], queryFn: () => api<{items: string[]}>("/targets")})
  const save = useSubmit<Monitor>(close)
  function submit(event: FormEvent<HTMLFormElement>) {
    const data = formData(event)
    const text = String(data.get("assertion") ?? "").trim()
    const key = String(data.get("assertion_key") ?? "").trim()
    const kind = data.get("assertion_kind")
    const accept = String(data.get("accept") ?? "").trim()
    let value: unknown = text
    if (kind === "json_equals") {
      try {value = JSON.parse(text)} catch { /* Treat unquoted text as a string. */ }
    }
    const body = {
      name: data.get("name"), method: data.get("method"), timeout_ms: Number(data.get("timeout")),
      interval_s: Number(data.get("interval")), expected_codes: String(data.get("codes")).split(",").map(Number),
      slow_ms: Number(data.get("slow")) || null, fail_threshold: Number(data.get("failure")),
      recover_threshold: Number(data.get("recovery")), headers: accept ? {accept} : {},
      assertion: text ? {kind, key: key || null, value} : null,
    }
    if (monitor) save.mutate({route: "/monitors/" + monitor.id, method: "PATCH", body: {...body, version: monitor.config_version}})
    else save.mutate({route: "/monitors", method: "POST", body: {...body, project_id: data.get("project"), target_key: data.get("target")}})
  }
  if (projects.isPending || targets.isPending) return <Loading/>
  if (projects.isError || targets.isError) return <ErrorBox error={projects.error ?? targets.error}/>
  if (!projects.data.items.length && !monitor) return <><p className="padded muted">Create a project to group your monitor.</p><ProjectForm close={() => void projects.refetch()}/></>
  return <form className="form-stack" onSubmit={submit}>
    <label>Monitor name<input name="name" defaultValue={monitor?.name} required maxLength={100} autoFocus placeholder="Gateway health"/></label>
    {!monitor && <div className="form-grid"><label>Project<select name="project">{projects.data.items.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
      <label>Approved fixture<select name="target" defaultValue="cycle">{targets.data.items.map(target => <option key={target}>{target}</option>)}</select></label></div>}
    <div className="form-grid"><label>Interval<select name="interval" defaultValue={monitor?.interval_s ?? 60}>{[60, 120, 300, 900].map(value => <option key={value} value={value}>{value / 60} min</option>)}</select></label>
      <label>Timeout (ms)<input name="timeout" type="number" min="1000" max="10000" defaultValue={monitor?.timeout_ms ?? 5000} required/></label></div>
    <div className="form-grid"><label>Method<select name="method" defaultValue={monitor?.method ?? "GET"}><option>GET</option><option>HEAD</option></select></label>
      <label>Expected HTTP codes<input name="codes" pattern="[0-9, ]+" defaultValue={monitor?.expected_codes.join(", ") ?? "200"} required/></label></div>
    <details className="advanced"><summary>Advanced evidence rules</summary>
      <div className="form-grid"><label>Degrade over (ms)<input name="slow" type="number" min="1" max="10000" defaultValue={monitor?.slow_ms ?? ""}/></label>
        <label>Accept header<input name="accept" maxLength={100} defaultValue={monitor?.headers.accept ?? ""}/></label>
        <label>Failures to open<input name="failure" required type="number" min="1" max="5" defaultValue={monitor?.fail_threshold ?? 2}/></label>
        <label>Successes to resolve<input name="recovery" required type="number" min="1" max="5" defaultValue={monitor?.recover_threshold ?? 2}/></label>
        <label>Body assertion<select name="assertion_kind" defaultValue={monitor?.assertion?.kind ?? "contains"}><option value="contains">Contains text</option><option value="json_equals">JSON field equals</option></select></label>
        <label>JSON field<input name="assertion_key" maxLength={100} defaultValue={monitor?.assertion?.key ?? ""}/></label></div>
      <label>Expected value<input name="assertion" maxLength={500} defaultValue={monitor?.assertion?.value == null ? "" : String(monitor.assertion.value)}/></label>
    </details>
    {save.isError && <ErrorBox error={save.error}/>}<FormButtons working={save.isPending} close={close} label={monitor ? "Save settings" : "Create monitor"}/>
  </form>
}
function CreateMonitor() {
  const {workspace} = useWorkspace()
  return canEdit(workspace) ? <Modal title="Create monitor" trigger={<><Plus size={17}/> New monitor</>}>{close => <MonitorForm close={close}/>}</Modal> : null
}
function MonitorTable({items}: {items: Monitor[]}) {
  if (!items.length) return <Empty title="No monitors found" detail="Add an approved fixture to begin collecting observations."/>
  return <div className="table-wrap"><table><thead><tr><th>Monitor</th><th>Status</th><th>Interval</th><th>Latency</th><th>Last observation</th></tr></thead><tbody>
    {items.map(item => <tr key={item.id}><td><Link className="table-link" to={"/workspace/monitors/" + item.id}>{item.name}</Link><small>{item.target_key}</small></td>
      <td><Status value={item.status}/></td><td className="mono">{item.interval_s}s</td><td className="mono">{ms(item.latest_latency_ms)}</td><td>{time(item.last_evaluated_slot)}</td></tr>)}</tbody></table></div>
}
function IncidentTable({items}: {items: Incident[]}) {
  if (!items.length) return <Empty title="No incidents found" detail="Confirmed outages will appear here."/>
  return <div className="table-wrap"><table><thead><tr><th>Incident</th><th>State</th><th>Severity</th><th>Opened</th></tr></thead><tbody>
    {items.map(item => <tr key={item.id}><td><Link className="table-link" to={"/workspace/incidents/" + item.id}>{item.monitor_name ?? "Monitor outage"}</Link></td>
      <td><Status value={item.resolved_at ? "resolved" : "open"}/></td><td className="capitalize">{item.severity}</td><td>{time(item.opened_at)}</td></tr>)}</tbody></table></div>
}
export function WorkspaceOverview() {
  const {workspace} = useWorkspace()
  const [params, setParams] = useSearchParams()
  const project = params.get("project") ?? ""
  const query = useTenant<Dashboard>("/dashboard" + (project ? "?project_id=" + encodeURIComponent(project) : ""))
  const projects = useTenant<Page<Project>>("/projects")
  const view = query.data
  return <><Header title="Overview" detail="Monitor activity and recent incident evidence for your workspace." actions={<CreateMonitor/>}/>
    <div className="toolbar"><SelectLabel name="Project filter"><select value={project}
      onChange={event => setParams(event.target.value ? {project: event.target.value} : {})}><option value="">All projects</option>
      {projects.data?.items.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></SelectLabel>
      {canEdit(workspace) && <Modal title="Create project" trigger={<><Plus size={16}/> Project</>}>{close => <ProjectForm close={close}/>}</Modal>}
      <span className="muted"><Clock3 size={14}/> {view?.worker?.canary_ok && Date.now() - Date.parse(view.worker.seen_at) < 45000 ? "Worker active" : "Worker signal unavailable"}</span></div>
    {query.isPending ? <Loading/> : query.isError ? <ErrorBox error={query.error}/> : view && <>
      <section className="metric-grid">
        <Metric label="Monitors" value={String(view.monitors.length)} detail="Current project view" icon={Activity} tone="cobalt"/>
        <Metric label="Operational" value={String(view.counts.healthy ?? 0)} detail="Observed healthy" icon={ShieldCheck} tone="green"/>
        <Metric label="Unknown or pending" value={String((view.counts.unknown ?? 0) + (view.counts.pending ?? 0))} detail="Waiting for qualified evidence" icon={Radio}/>
        <Metric label="Recent open incidents" value={String(view.recent_incidents.filter(item => !item.resolved_at).length)} detail="Based on recent incident activity" icon={CircleAlert} tone="red"/>
      </section>
      <article className="panel"><div className="panel-head"><h2>Monitors</h2><Link className="text-link" to="/workspace/monitors">View monitors <ArrowRight size={15}/></Link></div><MonitorTable items={view.monitors}/></article>
      <article className="panel"><div className="panel-head"><h2>Recent incidents</h2></div><IncidentTable items={view.recent_incidents}/></article></>}
  </>
}

export function MonitorsPage() {
  const [params, setParams] = useSearchParams()
  const [cursor, setCursor] = useState<string | null>(null)
  const query = useTenant<Page<Monitor>>("/monitors?limit=20" + (cursor ? "&cursor=" + cursor : ""))
  const search = params.get("q") ?? ""
  const sort = params.get("sort") ?? "recent"
  const items = (query.data?.items ?? []).filter(row => row.name.toLowerCase().includes(search.toLowerCase()))
  if (sort === "name") items.sort((left, right) => left.name.localeCompare(right.name))
  if (sort === "latency") items.sort((left, right) => (right.latest_latency_ms ?? -1) - (left.latest_latency_ms ?? -1))
  return <><Header title="Monitors" detail="Inspect current health and history for approved targets." actions={<CreateMonitor/>}/>
    <article className="panel"><div className="panel-head"><input aria-label="Filter monitors on this page" placeholder="Filter this page…" value={search} onChange={event => setParams({q: event.target.value, sort})}/>
      <SelectLabel name="Monitor sort"><select value={sort} onChange={event => setParams({q: search, sort: event.target.value})}>
        <option value="recent">Newest first</option><option value="name">Name</option><option value="latency">Highest latency</option></select></SelectLabel></div>
      {query.isPending ? <Loading/> : query.isError ? <ErrorBox error={query.error}/> : <MonitorTable items={items}/>}
      <Pagination cursor={cursor} next={query.data?.next_cursor} choose={setCursor}/>
    </article></>
}
function Pagination({cursor, next, choose}: {cursor: string | null; next?: string | null; choose: (value: string | null) => void}) {
  return cursor || next ? <div className="panel-footer">
    {cursor && <button className="button secondary" onClick={() => choose(null)}>First page</button>}
    {next && <button className="button secondary" onClick={() => choose(next)}>Next page <ArrowRight size={14}/></button>}</div> : null
}
export function MonitorDetail() {
  const {workspace} = useWorkspace()
  const {mid} = useParams()
  const [cursor, setCursor] = useState<string | null>(null)
  const [bucket, setBucket] = useState(60)
  const route = "/monitors/" + mid
  const monitor = useTenant<Monitor>(route)
  const checks = useTenant<Page<Check>>(route + "/checks?limit=20" + (cursor ? "&cursor=" + cursor : ""))
  const analytics = useTenant<Analytics>(route + "/analytics?bucket=" + bucket)
  const action = useSubmit<Monitor>()
  if (monitor.isPending) return <Loading/>
  if (monitor.isError) return <ErrorBox error={monitor.error}/>
  const row = monitor.data, stats = analytics.data?.summary
  return <><Header title={row.name} detail={"Controlled fixture · " + row.target_key + " · " + row.interval_s + "s interval"} back="/workspace/monitors"
    actions={canEdit(workspace) && <div className="actions"><button className="button secondary" disabled={action.isPending}
      onClick={() => action.mutate({route: route + "/pause", method: "PUT", body: {paused: row.status !== "paused"}})}>
      {row.status === "paused" ? <><Play size={16}/> Resume</> : <><Pause size={16}/> Pause</>}</button>
      <Modal title="Edit monitor" trigger="Edit monitor">{close => <MonitorForm monitor={row} close={close}/>}</Modal></div>}/>
    <div className="toolbar"><Status value={row.status}/><span className="muted">Last observation {time(row.last_evaluated_slot)}</span></div>
    {action.isError && <ErrorBox error={action.error}/>}
    {stats && <section className="metric-grid">
      <Metric label="Observed availability" value={pct(stats.availability)} detail={Math.round(stats.down_s) + " seconds observed down"} icon={Activity} tone="green"/>
      <Metric label="Coverage" value={pct(stats.coverage)} detail={Math.round(stats.unknown_s) + " seconds unknown"} icon={ShieldCheck} tone="cobalt"/>
      <Metric label="P95 latency" value={ms(stats.p95_ms)} detail={"P50 " + ms(stats.p50_ms) + " · P99 " + ms(stats.p99_ms)} icon={Clock3} tone="purple"/>
      <Metric label="Error rate" value={pct(stats.error_rate)} detail={Math.round(stats.excluded_s) + " seconds excluded"} icon={CircleAlert}/>
    </section>}
    <article className="panel"><div className="panel-head"><div><h2>Response time</h2><p>P95 by time bucket over the last 24 hours</p></div>
      <SelectLabel name="Analytics bucket"><select value={bucket} onChange={event => setBucket(Number(event.target.value))}><option value={15}>15 min</option><option value={60}>1 hour</option><option value={240}>4 hours</option></select></SelectLabel></div>
      {analytics.isError ? <ErrorBox error={analytics.error}/> : analytics.isPending ? <Loading/> : <LatencyChart data={analytics.data.buckets.map(row => ({at: row.start, value: row.p95_ms}))}/>}</article>
    <article className="panel"><div className="panel-head"><h2>Check history</h2></div>
      {checks.isPending ? <Loading/> : checks.isError ? <ErrorBox error={checks.error}/> : <CheckTable checks={checks.data.items}/>}
      <Pagination cursor={cursor} next={checks.data?.next_cursor} choose={setCursor}/></article></>
}

export function IncidentsPage() {
  const [params, setParams] = useSearchParams()
  const query = useTenant<Page<Incident>>("/incidents?" + params.toString())
  function change(key: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    next.delete("cursor")
    setParams(next)
  }
  return <><Header title="Incidents" detail="The observations behind failures, acknowledgements, and recoveries."/>
    <article className="panel"><div className="panel-head"><div className="actions">
      <SelectLabel name="Incident state"><select value={params.get("state") ?? ""} onChange={event => change("state", event.target.value)}><option value="">All states</option><option value="open">Open</option><option value="resolved">Resolved</option></select></SelectLabel>
      <SelectLabel name="Incident severity"><select value={params.get("severity") ?? ""} onChange={event => change("severity", event.target.value)}><option value="">All severities</option><option>minor</option><option>major</option><option>critical</option></select></SelectLabel></div></div>
      {query.isPending ? <Loading/> : query.isError ? <ErrorBox error={query.error}/> : <IncidentTable items={query.data.items}/>}
      <Pagination cursor={params.get("cursor")} next={query.data?.next_cursor} choose={value => {const next = new URLSearchParams(params); if (value) next.set("cursor", value); else next.delete("cursor"); setParams(next)}}/>
    </article></>
}
export function IncidentDetail() {
  const {iid} = useParams()
  const {workspace} = useWorkspace()
  const path = "/incidents/" + iid
  const incident = useTenant<Incident>(path)
  const events = useTenant<Page<Event>>(path + "/events")
  const save = useSubmit<Incident>()
  if (incident.isPending) return <Loading/>
  if (incident.isError) return <ErrorBox error={incident.error}/>
  const row = incident.data
  return <><Header title="Incident detail" detail={"First failure observed " + time(row.first_failure_at)} back="/workspace/incidents"
    actions={canEdit(workspace) && !row.resolved_at && !row.acknowledged_at &&
      <button className="button primary" disabled={save.isPending} onClick={() => save.mutate({route: path + "/acknowledgement", method: "PUT"})}>Acknowledge</button>}/>
    <div className="toolbar"><Status value={row.resolved_at ? "resolved" : "open"}/>{row.acknowledged_at && <span>Acknowledged {time(row.acknowledged_at)}</span>}
      {canEdit(workspace) && <SelectLabel name="Severity"><select value={row.severity} disabled={save.isPending} onChange={event => save.mutate({route: path + "/severity", method: "PATCH", body: {severity: event.target.value}})}>
      <option value="minor">Minor</option><option value="major">Major</option><option value="critical">Critical</option></select></SelectLabel>}</div>
    {save.isError && <ErrorBox error={save.error}/>}
    <article className="panel"><div className="panel-head"><div><h2>Evidence timeline</h2><p>Confirmed state transitions and operator activity</p></div></div>
      {events.isPending ? <Loading/> : events.isError ? <ErrorBox error={events.error}/> : <Timeline events={events.data.items}/>}</article></>
}
