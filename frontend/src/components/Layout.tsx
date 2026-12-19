import { useEffect, useState, type CSSProperties } from "react";
import UpdatePrompt from "./UpdatePrompt";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import Breadcrumb from "./Breadcrumb";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { DEPARTMENTS, allowedScreens, departmentOf } from "../lib/departments";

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
  const { pathname } = useLocation();
  const current = departmentOf(pathname)?.id;
  const home = (to: string, label: string, mark: string) => (
    <NavLink to={to} end title={label} className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}>
      <span className="tile plain" aria-hidden>{mark}</span><span className="lbl">{label}</span>
    </NavLink>
  );
  return (
    <nav className={`sidebar${collapsed ? " collapsed" : ""}`} aria-label="Main">
      <div className="brand">{collapsed ? "A" : <>Aso <span>ERP</span></>}</div>
      {home("/", "Dashboard", "D")}
      {can("core.approval.view") && home("/approvals", "Approvals", "A")}
      <div className="nav-group" role="presentation">Departments</div>
      {DEPARTMENTS.filter((d) => allowedScreens(d, can).length > 0).map((d) => (
        <Link key={d.id} to={`/d/${d.id}`} title={d.name} aria-current={current === d.id ? "page" : undefined}
          className={`nav-link${current === d.id ? " active" : ""}`} style={{ "--dept": d.colour } as CSSProperties}>
          <span className="tile" aria-hidden>{d.name[0]}</span><span className="lbl">{d.name}</span>
        </Link>
      ))}
    </nav>
  );
}

/** The screens of the department you are in, as tabs, so you can move between them without going back. */
export function ScreenTabs() {
  const { can } = useAuth();
  const { pathname } = useLocation();
  const dept = departmentOf(pathname);
  if (!dept) return null;
  const screens = allowedScreens(dept, can);
  if (screens.length < 2) return null;
  return (
    <nav className="tabs" aria-label={`${dept.name} screens`} style={{ "--dept": dept.colour } as CSSProperties}>
      <Link to={`/d/${dept.id}`} className={pathname === `/d/${dept.id}` ? "active" : ""}>{dept.name}</Link>
      {screens.map((x) => <NavLink key={x.to} to={x.to} className={({ isActive }) => (isActive ? "active" : "")}>{x.label}</NavLink>)}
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
  const { pathname } = useLocation();
  const [navOpen, setNavOpen] = useState(false);
  const [narrow, setNarrow] = useState(() => typeof window.matchMedia === "function" && window.matchMedia("(max-width: 1024px)").matches);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(max-width: 1024px)");
    const on = () => { setNarrow(mq.matches); if (!mq.matches) setNavOpen(false); };
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  useEffect(() => { setNavOpen(false); }, [pathname]);
  useEffect(() => {
    if (!navOpen) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setNavOpen(false); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [navOpen]);
  const hideNav = narrow && !navOpen;
  return (
    <div className={`shell${collapsed ? " is-collapsed" : ""}${navOpen ? " nav-open" : ""}`}>
      <div inert={hideNav} style={{ display: "contents" }}><Sidebar collapsed={collapsed} /></div>
      <div className="scrim" onClick={() => setNavOpen(false)} aria-hidden="true" />
      <div className="main">
        <header className="topbar">
          <button className="secondary menu-btn" onClick={() => setNavOpen((o) => !o)} aria-label={navOpen ? "Close menu" : "Open menu"} aria-expanded={navOpen}>☰ Menu</button>
          <button className="secondary collapse-btn" onClick={toggle} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed}>☰</button>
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
        <ScreenTabs />
        <main className="content"><Breadcrumb /><Outlet /></main>
        <UpdatePrompt />
      </div>
    </div>
  );
}
