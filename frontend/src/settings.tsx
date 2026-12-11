import {useState} from "react"
import {useMutation, useQueryClient} from "@tanstack/react-query"
import {Bell, Globe2, Plus} from "lucide-react"
import {Link} from "react-router-dom"
import {api, time, type Monitor, type Page, type User, type Workspace} from "./api"
import {Empty, ErrorBox, Loading, Modal, SelectLabel} from "./ui"
import {canEdit, formData, FormButtons, Header, useSubmit, useTenant, useWorkspace} from "./workspace"

type Window = {id: string; monitor_id: string; monitor_name: string; starts_at: string; ends_at: string; cancelled_at: string | null; reason: string}
function localInput(value: string) {
  const date = new Date(value)
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}
function WindowForm({close, existing}: {close: () => void; existing?: Window}) {
  const monitors = useTenant<Page<Monitor>>("/monitors")
  const save = useSubmit(close)
  return <form className="form-stack" onSubmit={event => {
    const data = formData(event)
    const body = {reason: data.get("reason"), starts_at: new Date(String(data.get("start"))).toISOString(),
      ends_at: new Date(String(data.get("end"))).toISOString()}
    save.mutate(existing ? {route: "/maintenance-windows/" + existing.id, method: "PATCH", body} :
      {route: "/maintenance-windows", method: "POST", body: {...body, monitor_id: data.get("monitor")}})
  }}>
    {!existing && <label>Monitor<select name="monitor" required><option value="">Select a monitor</option>
      {monitors.data?.items.map(row => <option value={row.id} key={row.id}>{row.name}</option>)}</select></label>}
    <div className="form-grid"><label>Starts (local time)<input type="datetime-local" name="start" defaultValue={existing ? localInput(existing.starts_at) : ""} required/></label>
      <label>Ends (local time)<input type="datetime-local" name="end" defaultValue={existing ? localInput(existing.ends_at) : ""} required/></label></div>
    <label>Reason<input name="reason" maxLength={240} required defaultValue={existing?.reason}/></label>
    {save.isError && <ErrorBox error={save.error}/>}<FormButtons working={save.isPending} close={close}/>
  </form>
}
export function MaintenancePage() {
  const {workspace} = useWorkspace()
  const query = useTenant<Page<Window>>("/maintenance-windows")
  const cancel = useSubmit<void>()
  return <><Header title="Maintenance" detail="Schedule windows and exclude them from availability calculations."
    actions={canEdit(workspace) && <Modal title="Schedule maintenance" trigger={<><Plus size={17}/> New window</>}>{close => <WindowForm close={close}/>}</Modal>}/>
    {cancel.isError && <ErrorBox error={cancel.error}/>}
    <article className="panel">{query.isPending ? <Loading/> : query.isError ? <ErrorBox error={query.error}/> :
      !query.data.items.length ? <Empty title="No maintenance scheduled" detail="Upcoming and past windows will appear here."/> :
      <div className="table-wrap"><table><thead><tr><th>Monitor</th><th>Starts</th><th>Ends</th><th>Reason</th><th>Actions</th></tr></thead><tbody>
      {query.data.items.map(row => <tr key={row.id}><td>{row.monitor_name}</td><td>{time(row.starts_at)}</td><td>{time(row.ends_at)}</td><td>{row.reason}</td><td><div className="actions">
        {canEdit(workspace) && !row.cancelled_at && Date.parse(row.starts_at) > Date.now() &&
          <Modal title="Edit maintenance" trigger="Edit">{close => <WindowForm existing={row} close={close}/>}</Modal>}
        {row.cancelled_at ? "Cancelled" : canEdit(workspace) && Date.parse(row.ends_at) > Date.now() &&
          <button className="button secondary" disabled={cancel.isPending} onClick={() => cancel.mutate({route: "/maintenance-windows/" + row.id, method: "DELETE"})}>Cancel</button>}
      </div></td></tr>)}</tbody></table></div>}</article></>
}

type Delivery = {id: string; kind: string; incident_id: string; read_at: string | null; created_at: string}
type Channel = {id: string; label: string; kind: string; enabled: boolean; on_open: boolean; on_recover: boolean}
export function NotificationsPage() {
  const {workspace} = useWorkspace()
  const admin = canEdit(workspace)
  const inbox = useTenant<Page<Delivery>>("/notifications")
  const channels = useTenant<Page<Channel>>("/notification-channels", admin)
  const save = useSubmit()
  return <><Header title="Notifications" detail="Incident events delivered to the inbox and local mail capture."/>
    {save.isError && <ErrorBox error={save.error}/>}
    <article className="panel"><div className="panel-head"><h2>Inbox</h2><Bell size={17} className="muted"/></div>
      {inbox.isPending ? <Loading/> : inbox.isError ? <ErrorBox error={inbox.error}/> : !inbox.data.items.length ? <Empty title="You’re all caught up"/> :
        inbox.data.items.map(item => <div className="incident-row" key={item.id}><span className="service-icon"><Bell size={17}/></span>
          <div className="incident-name"><Link className="table-link" to={"/workspace/incidents/" + item.incident_id}>Incident {item.kind}</Link><p>{time(item.created_at)}</p></div>
          {admin && !item.read_at && <button className="button secondary" disabled={save.isPending} onClick={() => save.mutate({route: "/notifications/" + item.id + "/read", method: "PUT"})}>Mark read</button>}</div>)}</article>
    {admin && <article className="panel"><div className="panel-head"><div><h2>Channels</h2><p>Choose which events reach each channel.</p></div>
      {!channels.data?.items.some(row => row.kind === "mailpit") && <button className="button secondary" disabled={save.isPending} onClick={() =>
        save.mutate({route: "/notification-channels", method: "POST", body: {label: "Local Mailpit", kind: "mailpit"}})}><Plus size={15}/> Mailpit</button>}</div>
      {channels.isPending ? <Loading/> : channels.isError ? <ErrorBox error={channels.error}/> :
        channels.data.items.map(channel => <div className="incident-row" key={channel.id}>
          <div className="incident-name"><strong>{channel.label}</strong><p>{channel.kind}</p></div>
          {(["enabled", "on_open", "on_recover"] as const).map(key => <label className="check-control" key={key}><input type="checkbox" checked={channel[key]} disabled={save.isPending}
            onChange={event => save.mutate({route: "/notification-channels/" + channel.id, method: "PATCH", body: {[key]: event.target.checked}})}/>
            {key === "enabled" ? "Enabled" : key === "on_open" ? "Opening" : "Recovery"}</label>)}
          {channel.kind === "mailpit" && <button className="button secondary" disabled={save.isPending} onClick={() =>
            save.mutate({route: "/notification-channels/" + channel.id, method: "DELETE"})}>Remove</button>}
        </div>)}</article>}</>
}

type Member = {user_id: string; display_name: string; email: string; role: Workspace["role"]}
type StatusConfig = {id: string; title: string; slug: string; description: string; accent: string; published_at: string | null; components: {monitor_id: string; display_name: string}[]}
function StatusForm({pageId, close}: {pageId?: string; close: () => void}) {
  const existing = useTenant<StatusConfig>("/status-pages/" + pageId, !!pageId)
  const monitors = useTenant<Page<Monitor>>("/monitors")
  const save = useSubmit(close)
  const page = existing.data
  if ((pageId && existing.isPending) || monitors.isPending) return <Loading/>
  if (existing.isError || monitors.isError) return <ErrorBox error={existing.error ?? monitors.error}/>
  return <form className="form-stack" onSubmit={event => {
    const data = formData(event)
    const components = data.getAll("monitor").map(id => ({monitor_id: id, display_name: String(data.get("label-" + id)).trim()}))
    save.mutate({route: "/status-pages" + (pageId ? "/" + pageId : ""), method: pageId ? "PATCH" : "POST",
      body: {slug: data.get("slug"), title: data.get("title"), description: data.get("description"), accent: data.get("accent"), components}})
  }}>
    <label>Title<input name="title" required maxLength={100} defaultValue={page?.title} autoFocus/></label>
    <div className="form-grid"><label>Public slug<input name="slug" required pattern="[a-z0-9]+(-[a-z0-9]+)*" minLength={3} maxLength={48} defaultValue={page?.slug}/></label>
      <label>Accent<select name="accent" defaultValue={page?.accent ?? "cobalt"}><option>cobalt</option><option>teal</option><option>violet</option></select></label></div>
    <label>Description<textarea name="description" maxLength={320} defaultValue={page?.description}/></label>
    <fieldset><legend>Public components</legend>{monitors.data?.items.map(row => {
      const attached = page?.components.find(component => component.monitor_id === row.id)
      return <div className="component-form" key={row.id}><label className="check-control"><input name="monitor" value={row.id} defaultChecked={!!attached} type="checkbox"/>{row.name}</label>
        <input name={"label-" + row.id} aria-label={"Public label for " + row.name} defaultValue={attached?.display_name ?? row.name} maxLength={100}/></div>
    })}</fieldset>
    {save.isError && <ErrorBox error={save.error}/>}<FormButtons working={save.isPending} close={close}/>
  </form>
}
export function SettingsPage() {
  const {workspace, user, choose} = useWorkspace()
  const cache = useQueryClient()
  const people = useTenant<Page<Member>>("/members")
  const pages = useTenant<Page<StatusConfig>>("/status-pages")
  const owner = workspace.role === "owner"
  const [link, setLink] = useState("")
  const [feedback, setFeedback] = useState("")
  const save = useSubmit<{invite_link?: string}>(result => {
    if (result?.invite_link) setLink(result.invite_link)
    else setFeedback("Saved")
    void cache.invalidateQueries({queryKey: ["workspaces"]})
  })
  const profile = useMutation({
    mutationFn: (name: string) => api<User>("/users/me", "PATCH", {display_name: name}),
    onSuccess: updated => {cache.setQueryData(["session"], updated); setFeedback("Profile saved")},
  })
  const newWorkspace = useMutation({
    mutationFn: (name: string) => api<Workspace>("/workspaces", "POST", {name}),
    onSuccess: async row => {await cache.invalidateQueries({queryKey: ["workspaces"]}); choose(row.id)},
  })
  return <><Header title="Settings" detail="Manage your account, team, and public status pages."
    actions={<Modal title="Create workspace" trigger={<><Plus size={16}/> Workspace</>}>{close =>
      <form className="form-stack" onSubmit={event => newWorkspace.mutate(String(formData(event).get("name")), {onSuccess: close})}>
        <label>Workspace name<input name="name" required maxLength={100}/></label>
        {newWorkspace.isError && <ErrorBox error={newWorkspace.error}/>}<FormButtons working={newWorkspace.isPending} close={close} label="Create workspace"/>
      </form>}</Modal>}/>
    {(save.isError || profile.isError) && <ErrorBox error={save.error ?? profile.error}/>}
    {feedback && <p className="feedback" role="status">{feedback}</p>}
    <div className="settings-grid">
      <article className="panel"><div className="panel-head"><h2>Profile</h2></div><form className="form-stack" onSubmit={event => profile.mutate(String(formData(event).get("name")))}>
        <label>Email<input value={user.email} readOnly/></label><label>Display name<input name="name" defaultValue={user.display_name} required maxLength={80}/></label>
        <FormButtons working={profile.isPending}/></form></article>
      <article className="panel"><div className="panel-head"><h2>Workspace</h2></div><form key={workspace.id} className="form-stack"
          onSubmit={event => save.mutate({route: "", method: "PATCH", body: {name: formData(event).get("name")}})}>
        <label>Workspace name<input name="name" defaultValue={workspace.name} required readOnly={!owner}/></label><p className="muted">Your role is {workspace.role}.</p>
        {owner && <FormButtons working={save.isPending}/>}</form></article>
    </div>
    <article className="panel"><div className="panel-head"><div><h2>Members</h2><p>Workspace access and roles</p></div>
      {owner && <Modal title="Invite member" trigger={<><Plus size={16}/> Invite</>}>{close =>
        <form className="form-stack" onSubmit={event => save.mutate({route: "/invitations", method: "POST", body: Object.fromEntries(formData(event))}, {onSuccess: close})}>
          <label>Email<input name="email" required type="email" autoFocus/></label><label>Role<select name="role"><option>viewer</option><option>admin</option></select></label>
          {save.isError && <ErrorBox error={save.error}/>}<FormButtons working={save.isPending} close={close} label="Create invite link"/>
        </form>}</Modal>}</div>
      {link && <div className="panel-footer"><label className="invite-field">Invite link<input value={link} readOnly onFocus={event => event.currentTarget.select()}/></label></div>}
      {people.isPending ? <Loading/> : people.isError ? <ErrorBox error={people.error}/> : people.data.items.map(row =>
        <div key={row.user_id} className="incident-row"><div className="incident-name"><strong>{row.display_name}</strong><p>{row.email}</p></div>
          {owner ? <SelectLabel name={"Role for " + row.display_name}><select value={row.role} disabled={save.isPending} onChange={event =>
            save.mutate({route: "/members/" + row.user_id, method: "PATCH", body: {role: event.target.value}})}><option>owner</option><option>admin</option><option>viewer</option></select></SelectLabel> : row.role}
          {owner && row.user_id !== user.id && <button className="button secondary" disabled={save.isPending}
            onClick={() => save.mutate({route: "/members/" + row.user_id, method: "DELETE"})}>Remove</button>}
        </div>)}</article>
    <article className="panel"><div className="panel-head"><div><h2>Public status pages</h2><p>Publish approved components and their current health.</p></div>
      {canEdit(workspace) && <Modal title="Create status page" trigger={<><Plus size={16}/> New status page</>}>{close => <StatusForm close={close}/>}</Modal>}</div>
      {pages.isPending ? <Loading/> : pages.isError ? <ErrorBox error={pages.error}/> : !pages.data.items.length ? <Empty title="No status pages"/> :
        pages.data.items.map(page => <div className="incident-row" key={page.id}><span className="service-icon"><Globe2 size={17}/></span>
          <div className="incident-name"><strong>{page.title}</strong><p>{page.published_at ? "Published" : "Draft"}</p></div>
          {page.published_at && <Link className="text-link" to={"/status/" + page.slug}>View page</Link>}
          {canEdit(workspace) && <><Modal title="Edit status page" trigger="Edit">{close => <StatusForm pageId={page.id} close={close}/>}</Modal>
            <button className="button secondary" disabled={save.isPending} onClick={() => save.mutate({route: "/status-pages/" + page.id + "/publication", method: "PUT",
              body: {published: !page.published_at}})}>{page.published_at ? "Unpublish" : "Publish"}</button></>}
        </div>)}</article></>
}
