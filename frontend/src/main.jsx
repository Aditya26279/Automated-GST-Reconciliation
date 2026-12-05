import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { ArrowRight, Bell, Bot, CalendarDays, ChartNoAxesCombined, ChevronDown, ChevronRight, ClipboardCheck, FileSpreadsheet,
  FileStack, FileText, FlaskConical, Layers3, LayoutDashboard, ListChecks, LogOut, Menu, Moon, PanelLeftClose, PanelLeftOpen,
  Settings, ShieldCheck, Sun, Users, X } from "lucide-react";
import { Automation } from "./automation";
import { Dashboard } from "./dashboard";
import { Documents } from "./documents";
import { Audit, Notifications, Reports, SettingsPage, Suppliers } from "./management";
import { Reconciliation } from "./reconciliation";
import { api, Button, Confirm, fiscal, useAction, useData } from "./shared";
import "./styles.css";

function currentPeriod() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}
const navigation = [
  ["Workspace", [
    ["dashboard", "Dashboard", LayoutDashboard],
    ["purchase", "Purchase Invoices", FileText],
    ["gstr-2b", "GSTR-2B Records", FileStack],
    ["reconciliation", "Reconciliation", ClipboardCheck],
    ["automation", "RPA Automation", Bot],
  ]],
  ["Management", [
    ["suppliers", "Suppliers", Users],
    ["reports", "Reports", ChartNoAxesCombined],
    ["notifications", "Notifications", Bell],
    ["audit", "Audit Logs", ListChecks],
    ["settings", "Settings", Settings],
  ]],
];
const routes = Object.fromEntries(navigation.flatMap(([, items]) => items.map(([key, label]) => [key, label])));

function getRoute() {
  const [key, query] = window.location.hash.slice(1).split("?", 2);
  const page = Object.hasOwn(routes, key) ? key : "dashboard";
  return { page, status: page === "reconciliation" ? new URLSearchParams(query).get("status") ?? "" : "" };
}

function Brand() {
  return <div className="brand"><span className="brand-mark"><Layers3 size={24} strokeWidth={2.35} /></span>
    <span><strong>GST <span>Recon</span></strong></span></div>;
}

function Authentication({ onSession, notify }) {
  const [register, setRegister] = useState(false);
  const [values, setValues] = useState({ name: "", company: "", gstin: "", email: "", password: "" });
  const [busy, act] = useAction(notify);
  function field(key, label, type, attrs = {}) {
    return <label className="field">{label}<input value={values[key]} type={type} onChange={(e) => setValues({ ...values, [key]: e.target.value })}
      required {...attrs} /></label>;
  }
  function submit(event) {
    event.preventDefault();
    act(async () => {
      const result = await api(register ? "/auth/register" : "/auth/login", { method: "POST",
        body: register ? values : { email: values.email, password: values.password } });
      onSession(result);
    });
  }
  function launchDemo() {
    act(async () => {
      const result = await api("/auth/demo", { method: "POST" });
      onSession(result);
      notify("Demonstration data loaded. Reconciliation queued.");
    });
  }
  return <main className="auth-layout"><section className="auth-intro">
    <Brand />
    <div className="auth-story"><h1>Automated GST<br />reconciliation</h1>
      <p>Compare purchase invoices with GSTR-2B, resolve discrepancies, and export your results from one workspace.</p>
      <div className="auth-diagram" aria-hidden="true"><span><FileSpreadsheet size={27} /></span><i />
        <span className="auth-diagram-center"><ShieldCheck size={39} /></span><i /><span><ClipboardCheck size={27} /></span></div>
    </div>
    <div className="auth-footer"><ShieldCheck size={17} /> Local file imports · Private company workspaces</div>
  </section><section className="auth-form-side"><div className="auth-form-card">
    <div className="auth-mobile-brand"><Brand /></div>
    <h2>{register ? "Create your workspace" : "Sign in to GST Recon"}</h2>
    <p className="muted">{register ? "Set up a company workspace and its administrator account." : "Enter your credentials to open your company workspace."}</p>
    <form className="stack" onSubmit={submit}>
      {register && <>
        {field("name", "Full name", "text", { autoComplete: "name", maxLength: 100 })}
        {field("company", "Company name", "text", { autoComplete: "organization", maxLength: 160 })}
        {field("gstin", "Recipient GSTIN", "text", { maxLength: 15, minLength: 15, placeholder: "15-character GSTIN" })}
      </>}
      {field("email", "Email address", "email", { autoComplete: "email", maxLength: 160, placeholder: "you@company.com" })}
      {field("password", "Password", "password", { autoComplete: register ? "new-password" : "current-password",
        minLength: register ? 10 : undefined, maxLength: 128, placeholder: register ? "At least 10 characters" : "Enter your password" })}
      <Button icon={ArrowRight} kind="primary" busy={busy} type="submit">{register ? "Create workspace" : "Sign in"}</Button>
    </form>
    <p className="auth-switch">{register ? "Already have an account?" : "New to GST Recon?"}{" "}
      <button className="text-button" disabled={busy} onClick={() => setRegister(!register)}>{register ? "Sign in" : "Create a workspace"}</button></p>
    <div className="auth-demo"><Button icon={FlaskConical} disabled={busy} onClick={launchDemo}>Explore demo workspace</Button></div>
  </div></section></main>;
}

function App() {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(Boolean(sessionStorage.getItem("gst-token")));
  const [{ page, status }, setRoute] = useState(getRoute);
  const [period, setPeriodValue] = useState(currentPeriod);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("gst-collapsed") === "yes");
  const [drawer, setDrawer] = useState(false);
  const [profile, setProfile] = useState(false);
  const [signout, setSignout] = useState(false);
  const [theme, setTheme] = useState(() => localStorage.getItem("gst-theme") || "light");
  const [refresh, setRefresh] = useState(0);
  const [toast, setToast] = useState(null);
  const toastNode = useRef(null);
  const drawerButton = useRef(null);
  const closeDrawerButton = useRef(null);
  const notifications = useData(user ? "/notifications/unread" : null, refresh, 4500);
  const unread = notifications.data?.count ?? 0;

  function notify(message, type = "success") {
    setToast({ message, type });
  }
  const [busy, act] = useAction(notify);
  function navigate(key, filters) {
    const query = new URLSearchParams(filters).toString();
    window.location.hash = query ? `${key}?${query}` : key;
    setRoute(getRoute());
    setDrawer(false);
    setProfile(false);
    window.scrollTo(0, 0);
  }
  function closeDrawer() {
    setDrawer(false);
    requestAnimationFrame(() => drawerButton.current?.focus());
  }
  function setPeriod(value) {
    if (!/^20\d{2}-(0[1-9]|1[0-2])$/.test(value)) return;
    if (user) localStorage.setItem(`gst-period-${user.id}`, value);
    setPeriodValue(value);
  }
  function accept(result) {
    sessionStorage.setItem("gst-token", result.token);
    setUser(result.user);
    const storageKey = `gst-period-${result.user.id}`;
    const selected = result.period || localStorage.getItem(storageKey) || currentPeriod();
    setPeriodValue(selected);
    localStorage.setItem(storageKey, selected);
    navigate("dashboard");
  }
  const reload = () => setRefresh((value) => value + 1);

  useEffect(() => {
    const route = () => { setRoute(getRoute()); setDrawer(false); setProfile(false); };
    const expired = () => {
      sessionStorage.removeItem("gst-token");
      setUser(null);
      setSignout(false);
      notify("Your session has expired. Sign in again.", "error");
    };
    window.addEventListener("hashchange", route);
    window.addEventListener("gst-session-expired", expired);
    if (sessionStorage.getItem("gst-token")) api("/auth/me").then((profile) => {
      setUser(profile);
      setPeriodValue(localStorage.getItem(`gst-period-${profile.id}`) || localStorage.getItem("gst-period") || currentPeriod());
    })
      .catch((error) => notify(error.message, "error")).finally(() => setLoading(false));
    return () => { window.removeEventListener("hashchange", route); window.removeEventListener("gst-session-expired", expired); };
  }, []);

  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem("gst-theme", theme); }, [theme]);
  useEffect(() => {
    if (!drawer) return;
    const mobile = window.matchMedia("(max-width: 790px)");
    closeDrawerButton.current?.focus();
    const onEscape = (event) => { if (event.key === "Escape") closeDrawer(); };
    const onResize = (event) => { if (!event.matches) setDrawer(false); };
    window.addEventListener("keydown", onEscape);
    mobile.addEventListener("change", onResize);
    return () => {
      window.removeEventListener("keydown", onEscape);
      mobile.removeEventListener("change", onResize);
    };
  }, [drawer]);
  useEffect(() => {
    if (!toast) return;
    const node = toastNode.current;
    if (node?.showPopover && !node.matches(":popover-open")) node.showPopover();
    const timer = setTimeout(() => setToast(null), 5200);
    return () => clearTimeout(timer);
  }, [toast]);

  const props = { period, setPeriod, user, updateUser: setUser, refresh, notify, reload, navigate };
  const key = `${page}-${period}-${status}`;
  const screens = {
    dashboard: <Dashboard key={key} {...props} />,
    purchase: <Documents key={key} source="purchase" {...props} />,
    "gstr-2b": <Documents key={key} source="return" {...props} />,
    reconciliation: <Reconciliation key={key} initialStatus={status} {...props} />,
    automation: <Automation key={key} {...props} />,
    suppliers: <Suppliers key={key} {...props} />,
    reports: <Reports key={key} {...props} />,
    notifications: <Notifications key={key} {...props} />,
    audit: user?.role === "admin" ? <Audit key={key} {...props} /> : <Dashboard key={key} {...props} />,
    settings: <SettingsPage key={key} {...props} />,
  };
  return <>
    {loading ? <div className="loading-app"><Brand /><div className="skeleton-group" role="status" aria-label="Opening workspace"><div /><div /></div></div> :
      !user ? <Authentication onSession={accept} notify={notify} /> :
      <div className={`app-shell ${collapsed ? "collapsed" : ""} ${drawer ? "drawer-open" : ""}`}>
        <a href="#main-content" className="skip-link" onClick={(e) => { e.preventDefault(); document.getElementById("main-content").focus(); }}>Skip to content</a>
        {drawer && <button className="drawer-overlay" aria-label="Dismiss navigation overlay" tabIndex={-1} onClick={closeDrawer} />}
        <aside className="sidebar" id="workspace-sidebar"><div className="sidebar-brand"><Brand /><button className="icon-button desktop-collapse" aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          onClick={() => { localStorage.setItem("gst-collapsed", collapsed ? "no" : "yes"); setCollapsed(!collapsed); }}>
          {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}</button>
          <button ref={closeDrawerButton} className="icon-button sidebar-close" aria-label="Close navigation" onClick={closeDrawer}><X size={20} /></button></div>
          <nav aria-label="Workspace navigation">{navigation.map(([group, items]) => <div className="nav-group" key={group}>
            <p>{group}</p>{items.filter(([route]) => route !== "audit" || user.role === "admin").map(([route, label, Icon]) =>
              <a href={`#${route}`} key={route} title={label} className={route === page ? "active" : ""} aria-current={route === page ? "page" : undefined}
                onClick={(event) => { event.preventDefault(); navigate(route); }}><Icon size={18} /><span>{label}</span>
                {route === "notifications" && unread > 0 && <b>{unread > 99 ? "99+" : unread}</b>}</a>)}
          </div>)}</nav>
          <div className="workspace-label"><span><Layers3 size={17} /></span><div><strong>{user.company}</strong><small>{user.gstin}</small></div></div>
        </aside>
        <div className="content-shell" inert={drawer || undefined}><header className="topbar">
          <div className="breadcrumb"><button ref={drawerButton} className="icon-button mobile-menu" aria-label="Open navigation"
            aria-controls="workspace-sidebar" aria-expanded={drawer} onClick={() => setDrawer(!drawer)}><Menu size={22} /></button>
            <span>Workspace</span><ChevronRight size={14} /><strong>{routes[page]}</strong></div>
          <div className="top-tools">
            <label className="period-control"><CalendarDays size={17} /><input aria-label="Workspace return period" type="month" value={period}
              min="2000-01" max="2099-12" onChange={(e) => setPeriod(e.target.value)} /><span>{fiscal(period)}</span></label>
            <button className="icon-button theme-switch" aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? <Sun size={19} /> : <Moon size={19} />}</button>
            <button className="icon-button notification-button" aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`} onClick={() => navigate("notifications")}><Bell size={19} />{unread > 0 && <i />}</button>
            <div className="profile-control"><button className="profile-button" aria-label="Account menu" aria-expanded={profile} onClick={() => setProfile(!profile)}>
              <span className="avatar">{user.name.split(/\s+/).slice(0, 2).map((part) => part[0]).join("").toUpperCase()}</span>
              <span className="profile-title"><strong>{user.name}</strong><small>{user.role === "admin" ? "Administrator" : "Accountant"}</small></span><ChevronDown size={14} />
            </button>{profile && <div className="profile-menu">
              <button onClick={() => navigate("settings")}><Settings size={16} /> Profile and settings</button>
              <button onClick={() => { setSignout(true); setProfile(false); }}><LogOut size={16} /> Sign out</button></div>}</div>
          </div>
        </header>
        <main className="main-content" id="main-content" tabIndex={-1}>{screens[page]}</main>
        </div>
      </div>}
    {signout && <Confirm title="Sign out of GST Recon?" label="Sign out" busy={busy} onClose={() => setSignout(false)}
      onConfirm={() => act(async () => {
        await api("/auth/logout", { method: "POST" });
        sessionStorage.removeItem("gst-token");
        setUser(null);
        setSignout(false);
      })}>Your workspace data will be available when you sign in again.</Confirm>}
    {toast && <div ref={toastNode} popover="manual" className={`toast ${toast.type}`} role={toast.type === "error" ? "alert" : "status"}><i /><span>{toast.message}</span>
      <button className="icon-button" aria-label="Dismiss notification" onClick={() => setToast(null)}><X size={17} /></button></div>}
  </>;
}

createRoot(document.getElementById("root")).render(<App />);
