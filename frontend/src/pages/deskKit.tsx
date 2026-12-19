import { useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { errorText } from "../lib/errors";
import { useList } from "../components/useList";

export interface VariantRow { id: number; sku: string; name?: string }
export const co = (id: number | null) => `?company=${id ?? 0}`;
export const today = () => new Date().toISOString().slice(0, 10);

export function useVariants() {
  const v = useList<VariantRow>("/variants/?page_size=200");
  return { rows: v.rows, name: (id: number | null | undefined) => { const r = v.rows.find((x) => x.id === id); return r ? `${r.sku} ${r.name ?? ""}`.trim() : id ? `#${id}` : ""; } };
}
export function VariantOpts({ rows }: { rows: VariantRow[] }) { return <>{rows.map((r) => <option key={r.id} value={r.id}>{`${r.sku} ${r.name ?? ""}`.trim()}</option>)}</>; }

export function useBranches() {
  const { me, companyId } = useAuth();
  const c = me?.companies.find((x) => x.id === companyId) ?? me?.companies[0];
  return c?.branches ?? [];
}

/** Run an action, show its refusal in plain words, then refresh the lists. */
export function useAct(...reloads: Array<() => Promise<void>>) {
  const [msg, setMsg] = useState(""); const [busy, setBusy] = useState(false);
  async function act(path: string, method: string, json?: unknown): Promise<boolean> {
    setMsg(""); setBusy(true);
    try { await api(path, { method, json: json ?? {} }); for (const r of reloads) await r(); return true; }
    catch (x) { setMsg(errorText(x)); return false; }
    finally { setBusy(false); }
  }
  return { act, msg, busy, setMsg };
}

export const Err = ({ msg }: { msg: string }) => (msg ? <p role="alert" className="error">{msg}</p> : null);
export const Empty = ({ show, cols, text }: { show: boolean; cols: number; text: string }) => (show ? <tr><td colSpan={cols} className="muted">{text}</td></tr> : null);
