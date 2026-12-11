import {useId, useRef, useState, type ReactNode} from "react"
import {Activity, ArrowDownRight, ArrowUpRight, Check, ChevronDown, CircleAlert, CircleDot, Clock3, Pause, Radio, X} from "lucide-react"
import {Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis} from "recharts"
import {ms, shortTime, time, type Event} from "./api"

export const names: Record<string, string> = {
  healthy: "Operational", pass: "Passed", fail: "Failed", degraded: "Degraded",
  slow: "Slow", suspect: "Suspected failure", suspected: "Suspected failure", down: "Down",
  recovering: "Recovering", pending: "Pending", paused: "Paused", maintenance: "Maintenance",
  unknown: "Unknown", resolved: "Resolved", open: "Open",
}
export function Status({value}: {value: string}) {
  const Icon = value === "paused" ? Pause : value === "pending" ? Clock3 : CircleDot
  return <span className={"status status-" + value}><Icon size={12}/>{names[value] ?? value}</span>
}
export function Brand() {
  return <span className="brand"><span className="brand-icon"><Activity size={21}/></span>Pulse<span className="brand-period">.</span></span>
}
export function Empty({title, detail, action}: {title: string; detail?: string; action?: ReactNode}) {
  return <div className="empty"><span className="empty-symbol"><Radio size={22}/></span><h3>{title}</h3>{detail && <p>{detail}</p>}{action}</div>
}
export function ErrorBox({error, retry}: {error: unknown; retry?: () => void}) {
  return <div className="error-box" role="alert"><CircleAlert size={18}/><div>
    <strong>Pulse couldn’t complete that request</strong><p>{error instanceof Error ? error.message : "Try again in a moment."}</p>
    {retry && <button className="button secondary" onClick={retry}>Try again</button>}
  </div></div>
}
export function Loading() {
  return <div className="skeleton" role="status" aria-label="Loading"><div/><div/><div/></div>
}
export function Modal({trigger, title, children}: {trigger: ReactNode; title: string; children: (close: () => void) => ReactNode}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  const id = useId()
  return <><button className="button primary" onClick={() => {dialog.current?.showModal(); setOpen(true)}}>{trigger}</button>
    <dialog ref={dialog} aria-labelledby={id} className="dialog" onClose={() => setOpen(false)}><div className="dialog-title"><h2 id={id}>{title}</h2>
      <button className="icon-button" aria-label="Close" onClick={() => dialog.current?.close()}><X size={20}/></button></div>
      {open && children(() => dialog.current?.close())}
    </dialog></>
}
export function SelectLabel({name, children}: {name: string; children: ReactNode}) {
  return <label className="select-label"><span className="sr-only">{name}</span>{children}<ChevronDown className="select-arrow" size={13}/></label>
}
export function LatencyChart({data, label = "Response latency"}: {data: {at: string; value: number | null}[]; label?: string}) {
  const id = useId().replaceAll(":", "")
  const values = data.flatMap(point => point.value === null ? [] : [point.value])
  if (values.length < 2) return <Empty title="Waiting for latency data" detail="Pulse needs at least two recorded HTTP responses to draw a trend."/>
  return <div className="chart" role="img" aria-label={label + ". Observed range " + ms(Math.min(...values)) + " to " + ms(Math.max(...values)) + "."}>
    <ResponsiveContainer width="100%" height="100%">
      <AreaChart data={data} margin={{top: 8, right: 12, bottom: 0, left: -8}}>
        <defs><linearGradient id={id} x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="var(--accent)" stopOpacity={.28}/><stop offset="100%" stopColor="var(--accent)" stopOpacity={.02}/></linearGradient></defs>
        <CartesianGrid stroke="var(--line)" strokeDasharray="4 5" vertical={false}/>
        <XAxis dataKey="at" tickFormatter={shortTime} stroke="var(--muted)" tickLine={false} axisLine={false} minTickGap={38} tickMargin={10} fontSize={10}/>
        <YAxis stroke="var(--muted)" tickLine={false} axisLine={false} tickFormatter={value => String(value) + "ms"} fontSize={10} width={59} domain={[0, "auto"]}/>
        <Tooltip labelFormatter={value => time(String(value))} formatter={value => [ms(Number(value)), "Latency"]} contentStyle={{background: "var(--panel)", border: "1px solid var(--line)", borderRadius: 8, fontSize: 12}}/>
        <Area type="monotone" dataKey="value" stroke="var(--accent-strong)" strokeWidth={2} fill={"url(#" + id + ")"} isAnimationActive={false} connectNulls={false}/>
      </AreaChart>
    </ResponsiveContainer>
  </div>
}
const eventTitles: Record<string, string> = {opened: "Outage confirmed", recovered: "Incident resolved", recovery_started: "Recovery started", recovery_interrupted: "Recovery interrupted", acknowledged: "Incident acknowledged", severity_changed: "Severity updated", archived: "Monitor archived"}
export function Timeline({events}: {events: Event[]}) {
  return <ol className="timeline">{[...events].sort((a, b) => Date.parse(a.occurred_at) - Date.parse(b.occurred_at)).map((event, index) => {
    const evidence = event.kind === "opened" && event.details.failures !== undefined
      ? event.details.failures + " of " + event.details.failure_threshold + " required failures"
      : event.details.successes !== undefined && Number(event.details.successes) > 0
        ? event.details.successes + " of " + event.details.recovery_threshold + " required successes"
        : null
    const Icon = event.kind === "recovered" ? Check : event.kind === "opened" ? ArrowDownRight : ArrowUpRight
    return <li key={event.occurred_at + index}><span className={"event-icon " + event.kind}><Icon size={15}/></span><div><strong>{eventTitles[event.kind] ?? event.kind}</strong>{evidence && <p>{evidence}{event.details.reason ? " · " + String(event.details.reason).replaceAll("_", " ") : ""}</p>}</div><time>{time(event.occurred_at)}</time></li>
  })}</ol>
}
