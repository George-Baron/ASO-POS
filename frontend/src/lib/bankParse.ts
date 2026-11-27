/** Pasted statement text: one line per row, "date, description, amount" (date as YYYY-MM-DD, money out as a minus sign). */
export function parseStatement(text: string): { lines: { txn_date: string; description: string; amount: string }[]; error: string } {
  const out: { txn_date: string; description: string; amount: string }[] = [];
  const rows = text.split(/\r?\n/).map((r) => r.trim()).filter(Boolean);
  for (const [i, row] of rows.entries()) {
    const cells = row.split(",").map((c) => c.trim());
    if (cells.length < 2) return { lines: [], error: `Row ${i + 1}: use date, description, amount.` };
    const amount = cells[cells.length - 1].replace(/\s/g, "");
    // "1,000" splits into "1" and "000": refuse it rather than read 1000 as 0 or 1.
    if (cells.length >= 3 && /^\d{3}(\.\d+)?$/.test(amount) && /^-?\d{1,3}$/.test(cells[cells.length - 2])) return { lines: [], error: `Row ${i + 1}: the amount looks like it has a comma inside it. Write it without commas, for example 1000.` };
    const date = cells[0];
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return { lines: [], error: `Row ${i + 1}: the date must look like 2026-11-05.` };
    if (!/^-?\d+(\.\d{1,4})?$/.test(amount)) return { lines: [], error: `Row ${i + 1}: the amount must be a plain number (no commas inside it); money out has a minus sign.` };
    out.push({ txn_date: date, description: cells.slice(1, -1).join(", "), amount });
  }
  return { lines: out, error: out.length ? "" : "Paste at least one row." };
}

