import { Fragment, useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import Breadcrumb from "./Breadcrumb";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { NAV } from "../lib/nav";

type Theme = "system" | "light" | "dark";

function useTheme(): [Theme, (t: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    try { return (localStorage.getItem("aso.theme") as Theme) || "system"; } catch { return "system"; }
  });
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme);
    try { localStorage.setItem("aso.theme", theme); } catch { /* ignore */ }
  }, [theme]);
  return [theme, setTheme];
}

export function Sidebar({ collapsed = false }: { collapsed?: boolean }) {
  const { can } = useAuth();
  return (
    <nav className={`sidebar${collapsed ? " collapsed" : ""}`} aria-label="Main">
      <div className="brand">{collapsed ? "A" : <>Aso <span>ERP</span></>}</div>
      {NAV.filter((n) => n.permission === "" || can(n.permission)).map((n, i, shown) => (
        <Fragment key={n.to}>
        {n.group && shown[i - 1]?.group !== n.group && <div className="nav-group" role="presentation">{n.group}</div>}
        <NavLink to={n.to} end={n.to === "/"} title={n.label} className={({ isActive }) => (isActive ? "active" : "")}>
          <span className="ico" aria-hidden>{n.label[0]}</span><span className="lbl">{n.label}</span>
        </NavLink>
        </Fragment>
      ))}
    </nav>
  );
}

export function ScopeSelector() {
  const { me, companyId, branchId, selectCompany, selectBranch } = useAuth();
  if (!me || me.companies.length === 0) return null;
  const company = me.companies.find((c) => c.id === companyId);
  return (
    <>
      <select aria-label="Company" value={companyId ?? ""} onChange={(e) => selectCompany(Number(e.target.value))}>
        {me.companies.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select>
      <select aria-label="Branch" value={branchId ?? ""} onChange={(e) => selectBranch(e.target.value ? Number(e.target.value) : null)}>
        <option value="">All my branches</option>
        {company?.branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
      </select>
    </>
  );
}

function Bell() {
  const [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    const load = () => api<{ unread: number }>("/notifications/unread-count/").then((r) => live && setN(r.unread)).catch(() => {});
    void load();
    const t = setInterval(load, 30000);
    return () => { live = false; clearInterval(t); };
  }, []);
  return <Link to="/notifications" className="bell" title="Notifications" aria-label={`Notifications, ${n} unread`}>🔔{n > 0 && <span className="dot">{n}</span>}</Link>;
}

export default function Layout() {
  const { me, logout } = useAuth();
  const [theme, setTheme] = useTheme();
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem("aso.sidebar") === "collapsed"; } catch { return false; }
  });
  const toggle = () => setCollapsed((c) => {
    try { localStorage.setItem("aso.sidebar", c ? "open" : "collapsed"); } catch { /* ignore */ }
    return !c;
  });
  return (
    <div className={`shell${collapsed ? " is-collapsed" : ""}`}>
      <Sidebar collapsed={collapsed} />
      <div className="main">
        <header className="topbar">
          <button className="secondary" onClick={toggle} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed}>☰</button>
          <ScopeSelector />
          <input type="search" disabled aria-label="Global search (not yet available)" placeholder="Search — coming in a later phase" title="Global search is a placeholder; it is not wired up yet." style={{ minWidth: 220 }} />
          <span className="spacer" />
          <Bell />
          <select aria-label="Theme" value={theme} onChange={(e) => setTheme(e.target.value as Theme)}>
            <option value="system">Auto</option><option value="light">Light</option><option value="dark">Dark</option>
          </select>
          <Link to="/account">{me?.full_name || me?.email}</Link>
          <button className="secondary" onClick={() => void logout()}>Sign out</button>
        </header>
        <main className="content"><Breadcrumb /><Outlet /></main>
      </div>
    </div>
  );
}
