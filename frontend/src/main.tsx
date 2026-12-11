import "@fontsource-variable/geist"
import "@fontsource/ibm-plex-mono/latin-400.css"
import "./styles.css"

import {StrictMode, useEffect, useState, type ReactNode} from "react"
import {createRoot} from "react-dom/client"
import {QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient} from "@tanstack/react-query"
import {Activity, ArrowLeft, ArrowRight, ArrowUpRight, Bell, CalendarClock, CircleAlert, Globe2, LayoutDashboard, LogOut, Menu, Moon, Radio, Settings, Sun, X} from "lucide-react"
import {HashRouter, Link, Navigate, NavLink, Route, Routes, useLocation, useNavigate, useParams, useSearchParams} from "react-router-dom"
import {ApiError, api, ms, staticOnly, time, type PublicStatus, type User} from "./api"
import {CheckTable, componentLink, IncidentPreview, PublicOverview} from "./overview"
import {replay} from "./replay"
import {MaintenancePage, NotificationsPage, SettingsPage} from "./settings"
import {Brand, Empty, ErrorBox, LatencyChart, Loading, Status} from "./ui"
import {formData, Header, IncidentDetail, IncidentsPage, MonitorDetail, MonitorsPage, WorkspaceLayout, WorkspaceOverview} from "./workspace"

const queryClient = new QueryClient({defaultOptions: {queries: {retry: false, staleTime: 5000}}})
const portfolioOnly = staticOnly || import.meta.env.VITE_APP_MODE === "public"
const baseNavigation = [
  {name: "Overview", path: "", icon: LayoutDashboard},
  {name: "Monitors", path: "/monitors", icon: Radio},
  {name: "Incidents", path: "/incidents", icon: CircleAlert},
]

function Shell({children, user, mode}: {children: ReactNode; user: User | null; mode: "live" | "replay"}) {
  const route = useLocation()
  const navigate = useNavigate()
  const privateRoute = route.pathname.startsWith("/workspace") && !!user
  const root = privateRoute ? "/workspace" : "/demo"
  const [menu, setMenu] = useState(false)
  const [theme, setTheme] = useState(() => localStorage.getItem("pulse-theme") ?? "dark")
  const cache = useQueryClient()
  const signout = useMutation({mutationFn: () => api<void>("/auth/logout", "POST"), onSuccess: () => {
    cache.removeQueries({queryKey: ["tenant"]})
    cache.removeQueries({queryKey: ["workspaces"]})
    cache.setQueryData(["session"], null)
    navigate("/")
  }})
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem("pulse-theme", theme)
  }, [theme])
  useEffect(() => {setMenu(false)}, [route.pathname])
  const navigation = privateRoute ? [...baseNavigation,
    {name: "Maintenance", path: "/maintenance", icon: CalendarClock},
    {name: "Notifications", path: "/notifications", icon: Bell}] : baseNavigation
  return <div className="shell">
    <a className="skip" href="#main-content" onClick={event => {event.preventDefault(); document.getElementById("main-content")?.focus()}}>Skip to content</a>
    {menu && <button className="mobile-shade" aria-label="Close navigation" onClick={() => setMenu(false)}/>}
    <aside className={"sidebar " + (menu ? "is-open" : "")} aria-label="Navigation">
      <div className="brand-row"><Link to="/" aria-label="Pulse home"><Brand/></Link>
        <button className="icon-button mobile-close" onClick={() => setMenu(false)} aria-label="Close navigation"><X size={19}/></button></div>
      <div className="probe-label"><span><Activity size={16}/></span><div><strong>{privateRoute ? "Your workspace" : "Demo workspace"}</strong><small>{privateRoute ? "Local application" : "Controlled monitoring"}</small></div></div>
      <nav className="nav-group" aria-label="Dashboard">
        <p>WORKSPACE</p>
        {navigation.map(({name, path, icon: Icon}) => <NavLink to={root + path} end={path === ""} key={name}
          className={({isActive}) => "nav-item " + (isActive || (path === "" && route.pathname === "/") ? "active" : "")}><Icon size={17}/>{name}</NavLink>)}
        {privateRoute && <NavLink to="/workspace/settings" className="nav-item"><Settings size={17}/>Settings</NavLink>}
      </nav>
      <nav className="nav-group secondary-nav" aria-label="Public pages">
        <p>PUBLIC</p>
        <NavLink to="/status/pulse-demo" className="nav-item"><Globe2 size={17}/>Status page <ArrowUpRight size={14} className="nav-tail"/></NavLink>
        <NavLink to="/about" className="nav-item"><Activity size={17}/>About Pulse</NavLink>
      </nav>
      <div className="sidebar-bottom"><span className="side-bottom-icon">{user ? user.display_name.slice(0, 1).toUpperCase() : <Radio size={17}/>}</span>
        <div><strong>{user?.display_name ?? "Pulse Demo"}</strong><small>{user ? "Signed in" : mode === "live" ? "Live fixture data" : "Synthetic replay"}</small></div>
        {user && <button className="icon-button" aria-label="Sign out" onClick={() => signout.mutate()}><LogOut size={16}/></button>}</div>
    </aside>
    <div className="main-column">
      <header className="topbar"><div className="breadcrumbs"><button className="icon-button mobile-menu" aria-label="Open navigation" aria-expanded={menu} onClick={() => setMenu(true)}><Menu size={20}/></button>
        <Link to="/">Pulse</Link><span>/</span><strong>{privateRoute ? "Workspace" : "Monitoring"}</strong></div>
        <div className="top-actions"><span className="mode-indicator"><i/>{privateRoute ? "Local" : mode === "live" ? "Live demo" : "Demo mode"}</span>
          <button className="icon-button theme-button" aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"} onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
          {theme === "dark" ? <Sun size={18}/> : <Moon size={18}/>}</button></div>
      </header>
      <main id="main-content" tabIndex={-1} className="content">{signout.isError && <ErrorBox error={signout.error}/>}
        {children}<footer className="footer"><span>Pulse · API monitoring</span><Link to="/about">About this project <ArrowUpRight size={13}/></Link></footer></main>
    </div>
  </div>
}

function DemoMonitors({data}: {data: PublicStatus}) {
  return <><Header title="Monitors" detail="Explore the observations behind each controlled service."/>
    <article className="panel"><div className="table-wrap"><table><thead><tr><th>Monitor</th><th>Status</th><th>Latency</th><th>Last observation</th></tr></thead>
      <tbody>{data.components.map((row, index) => <tr key={row.name}>
        <td><Link className="table-link" to={componentLink(index)}>{row.name}</Link></td><td><Status value={row.status}/></td>
        <td className="mono">{ms(row.latency_ms)}</td><td>{time(row.last_observed_at)}</td></tr>)}</tbody>
    </table></div></article></>
}
function DemoMonitor({data}: {data: PublicStatus}) {
  const {index} = useParams()
  const row = data.components[Number(index)]
  if (!row) return <Empty title="Monitor unavailable" action={<Link to="/demo/monitors">View monitors</Link>}/>
  const checks = row.checks ?? []
  return <><Header title={row.name} detail={"HTTP monitor · " + (row.interval_s ?? "—") + "s interval"} back="/demo/monitors" actions={<Status value={row.status}/>}/>
    <article className="panel"><div className="panel-head"><h2>Response time</h2></div>
      <LatencyChart data={[...checks].reverse().map(check => ({at: check.scheduled_at, value: check.latency_ms}))}/></article>
    <article className="panel"><div className="panel-head"><h2>Check evidence</h2></div><CheckTable checks={checks.slice(0, 20)}/></article></>
}
function StatusPage({demo, mode}: {demo: PublicStatus; mode: string}) {
  const {slug} = useParams()
  const query = useQuery({
    queryKey: ["status", slug], queryFn: () => api<PublicStatus>("/public/status-pages/" + encodeURIComponent(slug ?? "")),
    enabled: !staticOnly && slug !== "pulse-demo", refetchInterval: 15000,
  })
  const featured = slug === "pulse-demo"
  const data = featured ? demo : query.data
  if (!data && query.isLoading) return <Loading/>
  if (!data) return <Empty title="Status page unavailable" detail="Check the address or open the demo status page." action={<Link to="/status/pulse-demo">Demo status</Link>}/>
  const states = data.components.map(row => row.status)
  const status = !states.length || states.some(value => value === "unknown" || value === "pending")
    ? "Observation incomplete" : states.some(value => value === "down") ? "Service disruption"
    : states.some(value => value === "degraded" || value === "suspected" || value === "recovering")
      ? "Some services need attention" : states.some(value => value === "maintenance" || value === "paused")
        ? "Scheduled or paused monitoring" : "All services operational"
  return <div className={"status-layout accent-" + data.accent}><Header title={data.title} detail={data.description}/>
    <article className="panel status-banner"><span className="service-icon"><Activity size={23}/></span><div><h2>{status}</h2><p>{featured && mode === "replay" ? "Synthetic replay · " : ""}Last observation {time(data.observed_at)}</p></div></article>
    <article className="panel"><div className="panel-head"><h2>Components</h2></div>
      {data.components.map(row => <div className="incident-row" key={row.name}><div className="incident-name"><strong>{row.name}</strong><p>Last observed {time(row.last_observed_at)}</p></div><Status value={row.status}/></div>)}</article>
    <article className="panel"><div className="panel-head"><h2>Incident history</h2></div><IncidentPreview incidents={data.incidents}/></article>
  </div>
}
function About() {
  const repository = import.meta.env.VITE_REPOSITORY_URL
  return <><Header title="About Pulse" detail="API monitoring with evidence you can follow."/>
    <article className="panel about-card"><Activity size={30}/><h2>From first failure to sustained recovery</h2><p>Pulse checks controlled HTTP targets on a schedule. PostgreSQL coordinates independent workers and keeps the incident timeline tied to the observations that changed its state.</p>
      <p>Use the demo to follow a Gateway API incident. Open a monitor to see its response times and check evidence, then see what customers would see on the status page.</p>
      <div className="actions"><Link className="button primary" to="/demo"><ArrowLeft size={16}/> Back to demo</Link>{repository && <a className="button secondary" href={repository}>Source repository <ArrowUpRight size={16}/></a>}</div>
    </article></>
}
function AuthForm({register = false}: {register?: boolean}) {
  const navigate = useNavigate()
  const cache = useQueryClient()
  const [params] = useSearchParams()
  const requested = params.get("next") ?? "/workspace"
  const destination = requested.startsWith("/invite/") ? requested : "/workspace"
  const submit = useMutation({mutationFn: (body: Record<string, FormDataEntryValue>) =>
    api<User>(register ? "/auth/register" : "/auth/login", "POST", body),
    onSuccess: user => {cache.setQueryData(["session"], user); navigate(destination, {replace: true})},
  })
  if (portfolioOnly) return <Empty title="Read-only portfolio demo" detail="Run the local stack to create and manage a workspace."
    action={<Link className="button primary" to="/demo">Explore demo <ArrowRight size={16}/></Link>}/>
  return <div className="auth-layout"><article className="panel"><div className="panel-head"><div><h1>{register ? "Create an account" : "Sign in to Pulse"}</h1>
    <p>{register ? "A workspace will be created for you." : "Open your local monitoring workspace."}</p></div></div>
    <form className="form-stack" onSubmit={event => submit.mutate(Object.fromEntries(formData(event)))}>
      {register && <label>Display name<input name="display_name" autoComplete="name" maxLength={80} required/></label>}
      <label>Email<input name="email" type="email" autoComplete="email" required/></label>
      <label>Password<input name="password" autoComplete={register ? "new-password" : "current-password"} type="password" minLength={register ? 12 : 1} required/></label>
      {submit.isError && <ErrorBox error={submit.error}/>}
      <button className="button primary" disabled={submit.isPending}>{submit.isPending ? "Please wait…" : register ? "Create account" : "Sign in"}</button>
      <Link className="text-link" to={(register ? "/login" : "/register") + (requested !== "/workspace" ? "?next=" + encodeURIComponent(requested) : "")}>{register ? "Already registered? Sign in" : "Create a local account"}</Link>
    </form></article></div>
}
function Invite({user}: {user: User | null}) {
  const {token} = useParams()
  const cache = useQueryClient()
  const accept = useMutation({mutationFn: () => api<void>("/auth/accept-invite", "POST", {token}),
    onSuccess: () => cache.invalidateQueries({queryKey: ["workspaces"]})})
  if (accept.isSuccess) return <Navigate to="/workspace" replace/>
  return <><Header title="Workspace invitation" detail="Sign in using the email address on your invitation."/>
    <article className="panel padded">{accept.isError && <ErrorBox error={accept.error}/>}
      {user ? <button className="button primary" disabled={accept.isPending} onClick={() => accept.mutate()}>Accept invitation</button> :
        <Link className="button primary" to={"/login?next=" + encodeURIComponent("/invite/" + token)}>Sign in to accept</Link>}</article></>
}
function App() {
  const session = useQuery({queryKey: ["session"], enabled: !portfolioOnly, queryFn: async () => {
    try {return await api<User>("/users/me")} catch (error) {
      if (error instanceof ApiError && (error.status === 401 || error.status === 404)) return null
      throw error
    }
  }})
  const query = useQuery({queryKey: ["demo"], enabled: !staticOnly, queryFn: () => api<PublicStatus>("/public/demo"), refetchInterval: 15000})
  const data = query.data ?? replay
  const mode = query.data ? "live" : "replay"
  const user = session.data ?? null
  const overview = <PublicOverview components={data.components} incidents={data.incidents} observed={data.observed_at} mode={mode} sampled={data.sampled_at}/>
  const protectedView = user ? <WorkspaceLayout user={user}/> : portfolioOnly
    ? <AuthForm/> : session.isPending ? <Loading/> : session.isError ? <ErrorBox error={session.error} retry={() => void session.refetch()}/> : <Navigate to="/login" replace/>
  return <Shell user={user} mode={mode}><Routes>
    <Route path="/" element={overview}/><Route path="/demo" element={overview}/>
    <Route path="/demo/monitors" element={<DemoMonitors data={data}/>}/>
    <Route path="/demo/monitors/:index" element={<DemoMonitor data={data}/>}/>
    <Route path="/demo/incidents" element={<><Header title="Incidents" detail={mode === "replay" ? "From the synthetic replay dataset." : "From the live controlled fixture."}/><article className="panel"><IncidentPreview incidents={data.incidents}/></article></>}/>
    <Route path="/status/:slug" element={<StatusPage demo={data} mode={mode}/>}/>
    <Route path="/about" element={<About/>}/>
    <Route path="/login" element={user ? <Navigate to="/workspace" replace/> : <AuthForm/>}/>
    <Route path="/register" element={user ? <Navigate to="/workspace" replace/> : <AuthForm register/>}/>
    <Route path="/invite/:token" element={<Invite user={user}/>}/>
    <Route path="/workspace" element={protectedView}>
      <Route index element={<WorkspaceOverview/>}/>
      <Route path="monitors" element={<MonitorsPage/>}/><Route path="monitors/:mid" element={<MonitorDetail/>}/>
      <Route path="incidents" element={<IncidentsPage/>}/><Route path="incidents/:iid" element={<IncidentDetail/>}/>
      <Route path="maintenance" element={<MaintenancePage/>}/><Route path="notifications" element={<NotificationsPage/>}/>
      <Route path="settings" element={<SettingsPage/>}/>
    </Route>
    <Route path="*" element={<Empty title="Page not found" action={<Link to="/">Go to overview</Link>}/>}/>
  </Routes></Shell>
}
createRoot(document.getElementById("root")!).render(<StrictMode><QueryClientProvider client={queryClient}><HashRouter><App/></HashRouter></QueryClientProvider></StrictMode>)
