import { useEffect, useState } from "react";
import { Bell, BookOpen, Building2, CheckCheck, Download, FileBarChart2, FileCheck2, FileWarning, FolderClock,
  Plus, Printer, Search, Shield, Trash2, Users } from "lucide-react";
import { api, Badge, Button, Confirm, DataState, dateTime, Empty, Modal, money, monthLabel, PageTitle,
  periodKey, Table, useAction, useData } from "./shared";

export function Suppliers({ period, refresh, notify, reload }) {
  const state = useData(`/suppliers${periodKey(period)}`, refresh);
  const [query, setQuery] = useState("");
  const [view, setView] = useState(null);
  const [form, setForm] = useState(null);
  const [busy, act] = useAction(notify);
  const save = () => act(async () => {
    await api(form.id ? `/suppliers/${form.id}` : "/suppliers", { method: form.id ? "PUT" : "POST", body: form });
    setForm(null);
    reload();
  }, "Supplier saved.");
  return <>
    <PageTitle title="Suppliers" description="Maintain supplier contacts and review their reconciliation history.">
      <Button icon={Plus} kind="primary" onClick={() => setForm({ name: "", gstin: "", email: "", phone: "" })}>Add supplier</Button>
    </PageTitle>
    <section className="panel"><header className="panel-header"><div><h2>Supplier directory</h2><p>{monthLabel(period)}</p></div>
      <label className="search-input"><Search size={17} /><input aria-label="Search suppliers" placeholder="Search name or GSTIN" value={query} onChange={(e) => setQuery(e.target.value)} /></label>
    </header>
    <DataState state={state}>{(data) => <Table rows={data.filter((row) => `${row.name} ${row.gstin} ${row.email}`.toLowerCase().includes(query.toLowerCase()))}
      caption="Supplier directory" empty="No suppliers found" columns={[
        { key: "name", title: "Supplier", sortKey: (r) => r.name, render: (r) => <b>{r.name}</b> },
        { key: "gstin", title: "GSTIN", sortKey: (r) => r.gstin, render: (r) => <code>{r.gstin}</code> },
        { key: "invoices", title: "Invoices", sortKey: (r) => r.invoices }, { key: "matched", title: "Matched", sortKey: (r) => r.matched },
        { key: "unmatched", title: "Unmatched", sortKey: (r) => r.unmatched }, { key: "outstanding", title: "Outstanding", sortKey: (r) => r.outstanding },
        { key: "gst", title: "Purchase GST", sortKey: (r) => Number(r.gst), render: (r) => money(r.gst) },
        { key: "contact", title: "Contact", render: (r) => r.email || r.phone || "—" },
        { key: "actions", title: "Actions", render: (r) => <div className="button-row">
          <button className="text-button" onClick={() => setView(r)}>View history</button>
          <button className="text-button" onClick={() => setForm(r)}>Edit</button></div> },
      ]} />}</DataState></section>
    {form && <Modal title={form.id ? "Edit supplier" : "Add supplier"} onClose={() => setForm(null)}>
      <form onSubmit={(event) => { event.preventDefault(); save(); }}>
        <div className="form-grid">{[["name", "Supplier name", "text"], ["gstin", "Supplier GSTIN", "text"], ["email", "Email", "email"], ["phone", "Phone", "tel"]].map(([key, label, type]) =>
          <label className="field" key={key}>{label}<input type={type} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })}
            required={key === "name" || key === "gstin"} maxLength={key === "gstin" ? 15 : key === "phone" ? 40 : 160} /></label>)}</div>
        <div className="dialog-actions"><Button onClick={() => setForm(null)}>Cancel</Button><Button busy={busy} type="submit" kind="primary">Save supplier</Button></div>
      </form></Modal>}
    {view && <Modal title={view.name} onClose={() => setView(null)} wide>
      <div className="preview-heading"><span><b>{view.gstin}</b><small>{[view.email, view.phone].filter(Boolean).join(" · ") || "No contact details"}</small></span></div>
      <Table caption="Supplier reconciliation history" rows={view.history} empty="No reconciliation history" columns={[
        { key: "period", title: "Period", render: (row) => monthLabel(row.period) },
        { key: "matched", title: "Matched", render: (row) => row.matched || 0 },
        { key: "unmatched", title: "Unmatched", render: (row) => row.unmatched || 0 },
        { key: "outstanding", title: "Outstanding", render: (row) => row.outstanding || 0 },
      ]} />
    </Modal>}
  </>;
}

const reportDetails = {
  complete: [FileBarChart2, "Summary and all classified results for the selected period."],
  matched: [FileCheck2, "Invoices that agree within the configured tolerance."],
  mismatch: [FileWarning, "Tax, date, GSTIN, partial matches, and manual review cases."],
  missing: [BookOpen, "Invoices missing from the purchase register or GSTR-2B."],
  duplicate: [FileWarning, "Invoice identities repeated within either source."],
  supplier: [Users, "Detailed invoice records grouped by supplier."],
  monthly: [FolderClock, "Reconciliation results ordered by invoice date."],
  itc: [Shield, "Flagged records for separate ITC review."],
  automation: [FolderClock, "Bot jobs, execution time, and file processing outcomes."],
};

export function Reports({ period, refresh, notify, user }) {
  const state = useData("/reports", refresh);
  const [print, setPrint] = useState(false);
  const printState = useData(print ? `/results${periodKey(period)}` : null, refresh);
  const [busy, act] = useAction(notify);
  return <>
    <PageTitle title="Reports" description="Download reconciliation and automation reports for the selected return period.">
      <Button icon={Printer} onClick={() => setPrint(true)}>Print reconciliation</Button>
    </PageTitle>
    <DataState state={state}>{(types) => <div className="report-grid">{Object.entries(types).map(([type, title]) => {
      const [Icon, description] = reportDetails[type];
      return <section className="panel report-card" key={type}><div className="metric-icon teal"><Icon size={19} /></div>
        <h2>{title}</h2><p>{description}</p><div className="button-row">
          {[["pdf", "PDF"], ["xlsx", "Excel"], ["csv", "CSV"]].map(([fmt, label]) => <Button key={fmt} icon={Download} disabled={busy}
            onClick={() => act(() => api(`/reports/${type}/${fmt}${periodKey(period)}`, { download: true }))}>{label}</Button>)}
        </div></section>;
    })}</div>}</DataState>
    {print && <Modal title="Print preview" onClose={() => setPrint(false)} wide>
      <DataState state={printState}>{(results) => <>
        <article className="print-content"><h1>GST reconciliation report</h1>
          <p>{user.company} · {user.gstin}</p><p>{monthLabel(period)} · Generated {new Date().toLocaleDateString("en-IN")}</p>
          <p>{results.length} results · {results.filter((result) => result.status === "Fully Matched").length} fully matched</p>
          <table><thead><tr>{["Invoice", "Supplier GSTIN", "Purchase GST", "GSTR-2B GST", "Difference", "Status"].map((key) => <th scope="col" key={key}>{key}</th>)}</tr></thead>
            <tbody>{results.map((row) => <tr key={row.id}><td>{(row.purchase || row.statement).invoice_number}</td>
              <td>{(row.purchase || row.statement).supplier_gstin}</td><td>{money(row.purchase?.gst)}</td><td>{money(row.statement?.gst)}</td>
              <td>{money(row.difference)}</td><td>{row.status}{row.demo && <small className="cell-sub">Demonstration</small>}</td></tr>)}</tbody></table>
          <p>Legal ITC eligibility requires separate assessment.</p>
        </article>
        <div className="dialog-actions"><Button icon={Printer} kind="primary" onClick={() => window.print()}>Print report</Button></div>
      </>}</DataState>
    </Modal>}
  </>;
}

export function Notifications({ refresh, notify, reload }) {
  const state = useData("/notifications", refresh, 4000);
  const [busy, act] = useAction(notify);
  const mark = (id) => act(async () => {
    await api(`/notifications/read${id ? `?identifier=${id}` : ""}`, { method: "POST" });
    reload();
  }, id ? undefined : "Notifications marked as read.");
  return <><PageTitle title="Notifications" description="Follow reconciliation outcomes and files that need attention.">
    <Button icon={CheckCheck} busy={busy} disabled={!state.data?.some((item) => !item.read)} onClick={() => mark()}>Mark all as read</Button>
  </PageTitle><section className="panel"><DataState state={state}>{(rows) => rows.length ?
    <ul className="notice-list">{rows.map((item) => <li key={item.id} className={item.read ? "" : "unread"}>
      <div className="metric-icon teal"><Bell size={17} /></div><div><b>{item.title}</b><p>{item.message}</p><small>{dateTime(item.created)}</small></div>
      {!item.read && <button className="text-button" disabled={busy} onClick={() => mark(item.id)}>Mark as read</button>}</li>)}</ul> :
    <Empty icon={Bell} title="You’re all caught up" description="Job outcomes and import alerts will appear here." />}</DataState></section></>;
}

export function Audit({ refresh }) {
  const state = useData("/audit", refresh);
  return <><PageTitle title="Audit logs" description="Track corrections, review decisions, settings updates, and data changes." />
    <section className="panel"><DataState state={state}>{(rows) => <Table rows={rows} caption="Workspace audit logs" columns={[
      { key: "created", title: "Timestamp", sortKey: (r) => r.created, render: (r) => dateTime(r.created) },
      { key: "user_id", title: "User", render: (r) => `#${r.user_id}` }, { key: "action", title: "Action" },
      { key: "detail", title: "Details", render: (r) => <span className="audit-detail">{Object.entries(r.detail).map(([key, value]) =>
        <span key={key}>{key.replaceAll("_", " ")} · {Array.isArray(value) ? value.join(", ") : String(value ?? "—")}</span>)}</span> },
    ]} />}</DataState></section></>;
}

export function SettingsPage({ user, updateUser, period, refresh, notify, reload }) {
  const admin = user.role === "admin";
  const info = useData(admin ? "/settings" : null, refresh);
  const members = useData(admin ? "/auth/members" : null, refresh);
  const [profile, setProfile] = useState({ name: user.name, new_password: "", current_password: "" });
  const [preferences, setPreferences] = useState(null);
  const [member, setMember] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const [busy, act] = useAction(notify);
  useEffect(() => { if (info.data) setPreferences(info.data); }, [info.data]);
  return <>
    <PageTitle title="Settings" description="Manage your profile, workspace policies, and access." />
    <div className="settings-grid">
      <section className="panel padded"><header className="card-title"><div className="metric-icon teal"><Building2 size={18} /></div><div><h2>Your profile</h2><p>{user.company} · {user.gstin}</p></div></header>
        <form className="stack" onSubmit={(e) => { e.preventDefault(); act(async () => {
          const updated = await api("/auth/me", { method: "PATCH", body: profile });
          updateUser(updated);
          setProfile({ name: updated.name, new_password: "", current_password: "" });
        }, "Profile updated."); }}>
          <label className="field">Full name<input required value={profile.name} onChange={(e) => setProfile({ ...profile, name: e.target.value })} /></label>
          <label className="field">Email<input readOnly value={user.email} /></label>
          <label className="field">New password<input type="password" autoComplete="new-password" minLength={10} value={profile.new_password} onChange={(e) => setProfile({ ...profile, new_password: e.target.value })} /></label>
          {profile.new_password && <label className="field">Current password<input required type="password" autoComplete="current-password" value={profile.current_password}
            onChange={(e) => setProfile({ ...profile, current_password: e.target.value })} /></label>}
          <div><Button kind="primary" busy={busy} type="submit">Save profile</Button></div>
        </form>
      </section>
      {admin && <section className="panel padded"><header className="card-title"><div className="metric-icon blue"><Shield size={18} /></div><div><h2>Reconciliation policy</h2><p>Tolerance and manual processing estimate</p></div></header>
        <DataState state={info}>{() => preferences && <form className="stack" onSubmit={(event) => { event.preventDefault(); act(async () => {
          await api("/settings", { method: "PATCH", body: { ...preferences, manual_seconds: Number(preferences.manual_seconds) } }); reload();
        }, "Reconciliation settings saved."); }}>
          <label className="field">Monetary tolerance (INR)<input type="number" min={0} max={10000} step="0.01" required value={preferences.tolerance}
            onChange={(e) => setPreferences({ ...preferences, tolerance: e.target.value })} /></label>
          <label className="field">Estimated manual seconds per invoice<input type="number" required min={5} max={3600} value={preferences.manual_seconds}
            onChange={(e) => setPreferences({ ...preferences, manual_seconds: e.target.value })} /></label>
          <p className="muted">Changes apply to future reconciliation runs.</p>
          <div><Button kind="primary" busy={busy} type="submit">Save policy</Button></div></form>}</DataState>
      </section>}
    </div>
    {admin && <>
      <section className="panel"><header className="panel-header"><div><h2>Workspace members</h2><p>Accountants can import data, review results, and run reconciliation.</p></div>
        <Button icon={Plus} onClick={() => setMember({ name: "", email: "", password: "" })}>Add accountant</Button></header>
        <DataState state={members}>{(rows) => <Table rows={rows} columns={[
          { key: "name", title: "Name" }, { key: "email", title: "Email" },
          { key: "role", title: "Role", render: (r) => <Badge color={r.role === "admin" ? "blue" : "neutral"}>{r.role === "admin" ? "Administrator" : "Accountant"}</Badge> },
        ]} />}</DataState>
      </section>
      <section className="panel padded danger-panel"><div><h2>Delete period data</h2><p>Remove invoice records, previews, results, and archived files for {monthLabel(period)}.</p></div>
        <Button icon={Trash2} kind="danger" onClick={() => setDeleting(true)}>Delete period data</Button></section>
    </>}
    {member && <Modal title="Add accountant" onClose={() => setMember(null)}><form className="stack" onSubmit={(e) => {
      e.preventDefault(); act(async () => {
        await api("/auth/members", { method: "POST", body: member }); setMember(null); reload();
      }, "Accountant added.");
    }}>{[["name", "Full name", "text"], ["email", "Email", "email"], ["password", "Initial password", "password"]].map(([key, label, type]) =>
      <label className="field" key={key}>{label}<input type={type} required minLength={key === "password" ? 10 : undefined} value={member[key]}
        onChange={(e) => setMember({ ...member, [key]: e.target.value })} /></label>)}
      <div className="dialog-actions"><Button onClick={() => setMember(null)}>Cancel</Button><Button type="submit" kind="primary" busy={busy}>Create accountant</Button></div></form></Modal>}
    {deleting && <Confirm title={`Delete ${monthLabel(period)} data?`} label="Delete permanently" onClose={() => setDeleting(false)}
      busy={busy} danger onConfirm={() => act(async () => {
        await api(`/period/${period}`, { method: "DELETE" }); setDeleting(false); reload();
      }, "Period data deleted.")}>This permanently deletes invoice data and its archived files for the selected period. Stop any active bot first.</Confirm>}
  </>;
}
