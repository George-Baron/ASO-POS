import { useEffect, useState } from "react";
import { api, type Page } from "../lib/api";

export interface VariantOption { id: number; sku: string; label: string; trackBatches?: boolean; trackExpiry?: boolean }
interface ProductRow { id: number; name: string; track_batches?: boolean; track_expiry?: boolean; variants: { id: number; sku: string; name: string }[] }

/** Search the catalogue by name, SKU or barcode and pick one variant. Works at any catalogue size (server-side search). */
export default function VariantPicker({ value, onChange, id, label = "Product" }: {
  value: VariantOption | null; onChange: (v: VariantOption | null) => void; id: string; label?: string;
}) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<VariantOption[]>([]);
  const [searched, setSearched] = useState(false);
  useEffect(() => {
    const term = q.trim();
    if (term.length < 2) { setHits([]); setSearched(false); return; }
    let live = true;
    const t = setTimeout(() => {
      api<Page<ProductRow>>(`/products/?q=${encodeURIComponent(term)}`).then((p) => {
        if (!live) return;
        setHits(p.results.flatMap((r) => r.variants.map((v) => ({ id: v.id, sku: v.sku, label: `${v.sku} · ${r.name}${v.name && v.name !== r.name ? ` (${v.name})` : ""}`, trackBatches: !!r.track_batches, trackExpiry: !!r.track_expiry }))));
        setSearched(true);
      }).catch(() => { if (live) { setHits([]); setSearched(true); } });
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [q]);

  if (value) {
    return (
      <div>
        <label htmlFor={id}>{label}</label>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <span id={id}>{value.label}</span>
          <button type="button" className="secondary" onClick={() => { onChange(null); setQ(""); }} aria-label={`Change ${label.toLowerCase()}`}>Change</button>
        </div>
      </div>
    );
  }
  return (
    <div>
      <label htmlFor={id}>{label}</label>
      <input id={id} type="search" value={q} placeholder="Search name, SKU or barcode" onChange={(e) => setQ(e.target.value)} autoComplete="off" />
      {hits.length > 0 && (
        <ul className="picker" role="listbox" aria-label={`${label} results`}>
          {hits.map((h) => <li key={h.id}><button type="button" role="option" aria-selected={false} onClick={() => onChange(h)}>{h.label}</button></li>)}
        </ul>
      )}
      {searched && hits.length === 0 && <p className="muted" style={{ margin: "4px 0 0" }}>No product matches “{q.trim()}”.</p>}
    </div>
  );
}
