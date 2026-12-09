import { Link, useLocation } from "react-router-dom";
import { departmentOf } from "../lib/departments";
import { NAV } from "../lib/nav";

const EXTRA: Record<string, string> = { "/notifications": "Notifications", "/account": "My account" };

export default function Breadcrumb() {
  const { pathname } = useLocation();
  if (pathname === "/") return <nav aria-label="Breadcrumb" className="crumbs muted">Dashboard</nav>;
  const dept = departmentOf(pathname);
  const onHub = pathname.startsWith("/d/");
  const label = onHub ? dept?.name ?? "Department" : NAV.find((n) => n.to === pathname)?.label ?? EXTRA[pathname] ?? pathname.slice(1);
  return (
    <nav aria-label="Breadcrumb" className="crumbs muted">
      <Link to="/">Dashboard</Link> <span aria-hidden>/</span>{" "}
      {dept && !onHub && <><Link to={`/d/${dept.id}`}>{dept.name}</Link> <span aria-hidden>/</span>{" "}</>}
      <span aria-current="page">{label}</span>
    </nav>
  );
}
