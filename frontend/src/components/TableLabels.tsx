import { useEffect } from "react";

/** Below 600px tables show as cards (see styles.css). Each cell then needs its column name; this copies it from the header
 *  onto the cell as data-label, for every table on the page, including ones that appear later. */
export function labelTables(root: ParentNode = document) {
  root.querySelectorAll("table").forEach((t) => {
    const heads = Array.from(t.querySelectorAll("thead th")).map((h) => (h.querySelector(".sr-only") ? "" : (h.textContent ?? "").trim())); // visually hidden headers (action columns) get no card label
    if (heads.length === 0) return;
    t.querySelectorAll("tbody tr, tfoot tr").forEach((tr) => {
      let col = 0;
      Array.from(tr.children).forEach((cell) => {
        const span = Number((cell as HTMLTableCellElement).colSpan || 1);
        if (!cell.hasAttribute("data-label")) cell.setAttribute("data-label", span > 1 ? "" : heads[col] ?? "");
        col += span;
      });
    });
  });
}

export default function TableLabels() {
  useEffect(() => {
    labelTables();
    let queued = false;
    const obs = new MutationObserver(() => { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; labelTables(); }); });
    obs.observe(document.body, { childList: true, subtree: true });
    return () => obs.disconnect();
  }, []);
  return null;
}
