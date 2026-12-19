import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "fake-indexeddb/auto";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { resetDb } from "./db";
import type { QueuedSale } from "./queue";
import Receipt from "./Receipt";
import { buildReceipt } from "./receipt";
import { saveVariants, type ReceiptText, type Variant } from "./store";

const text: ReceiptText = { company_name: "Aso Retail Ltd", branch_name: "Ikeja", currency: "NGN", header: "12 Market Rd\nTel 0800", footer: "Thank you" };
const v: Variant = { id: 1, sku: "RICE-1", name: "Rice", product_name: "Rice 50kg", unit: "bag", kind: "goods", track_batches: false, track_expiry: false, is_active: true, barcodes: [], price: "100.0000", price_list_id: 1 };
const sale = (o: Partial<QueuedSale> = {}): QueuedSale => ({
  id: "abcdef12-0000", status: "pending", created: "2026-11-15T10:00:00.000Z", total: "193.5000", change: "6.5000", cashier_name: "Ada",
  body: { client_txn_id: "abcdef12-0000", sold_at: "2026-11-15T10:00:00.000Z", cashier: 7,
    lines: [{ variant: 1, quantity: "2", unit_price: "100.0000", tax_rate: "7.5", discount_percent: "10" }],
    payments: [{ method: "card", amount: "100.0000", reference: "AUTH9" }, { method: "cash", amount: "93.5000" }] }, ...o });

beforeEach(async () => { await resetDb(); await saveVariants([v]); });

describe("receipt", () => {
  it("is built from the sale with the till's exact arithmetic, discount, payments and change", async () => {
    const r = await buildReceipt(sale(), text);
    expect(r.lines).toEqual([{ name: "Rice 50kg", sku: "RICE-1", qty: "2", unitPrice: "100.0000", discount: "10", net: "180.0000" }]);
    expect([r.subtotal, r.tax, r.total]).toEqual(["180.0000", "13.5000", "193.5000"]);
    expect(r.payments.map((p) => [p.label, p.reference])).toEqual([["Card", "AUTH9"], ["Cash", ""]]);
    expect(r.change).toBe("6.5000");
    expect(r.company).toBe("Aso Retail Ltd");
  });

  it("is provisional until the server has numbered the sale, then carries the real number", async () => {
    const p = await buildReceipt(sale(), text);
    expect(p.provisional).toBe(true);
    expect(p.reference).toBe("PROVISIONAL ABCDEF12");
    const o = await buildReceipt(sale({ status: "synced", receipt_no: "T01/000042" }), text);
    expect(o.provisional).toBe(false);
    expect(o.reference).toBe("T01/000042");
  });

  it("still prints when the item is no longer in the catalogue cache or no header was ever synced", async () => {
    const r = await buildReceipt(sale({ body: { ...sale().body, lines: [{ variant: 99, quantity: "1", unit_price: "5", tax_rate: "0", discount_percent: "0" }], payments: [{ method: "cash", amount: "5.0000" }] } }), undefined);
    expect(r.lines[0].name).toBe("Item #99");
    expect(r.company).toBe("");
  });

  it("the view shows the header, the provisional notice and the footer, and Print calls the browser's print", async () => {
    const print = vi.spyOn(window, "print").mockImplementation(() => {});
    const { saveRoster } = await import("./store");
    await saveRoster({ cashiers: [], valid_until: "2099-01-01T00:00:00Z", fetched_at: "", receipt: text });
    render(<Receipt sale={sale()} onClose={() => {}} />);
    expect(await screen.findByText("Aso Retail Ltd")).toBeInTheDocument();
    expect(screen.getByText(/12 Market Rd/)).toBeInTheDocument();
    expect(screen.getByText(/PROVISIONAL RECEIPT/)).toBeInTheDocument();
    expect(screen.getByText("Thank you")).toBeInTheDocument();
    expect(screen.getByText(/Change given/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Print receipt" }));
    await waitFor(() => expect(print).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/COPY/)).toBeNull(); // the first print is the original
  });

  it("a second print is marked COPY and logged as a reprint", async () => {
    vi.spyOn(window, "print").mockImplementation(() => {});
    const { allEvents } = await import("./events");
    render(<Receipt sale={sale()} cashier={7} onClose={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: "Print receipt" }));
    await userEvent.click(await screen.findByRole("button", { name: "Print a copy" }));
    expect(await screen.findByText(/COPY 1: NOT A NEW SALE/)).toBeInTheDocument();
    expect((await allEvents()).filter((e) => e.event === "reprint")).toHaveLength(1);
  });
});

import { plain } from "./decimal";
describe("plain()", () => {
  it("strips only fractional zeros, never whole-number digits", () => {
    expect(["10", "100", "10.0000", "100.5000", "0.0000", "0", "2.5", "1000.0100"].map(plain)).toEqual(["10", "100", "10", "100.5", "0", "0", "2.5", "1000.01"]);
  });
  it("a quantity of 10 and a 10% discount print as 10, not 1", async () => {
    const r = await buildReceipt(sale({ body: { ...sale().body, lines: [{ variant: 1, quantity: "10", unit_price: "5", tax_rate: "0", discount_percent: "20" }], payments: [{ method: "cash", amount: "40.0000" }] } }), text);
    expect([r.lines[0].qty, r.lines[0].discount]).toEqual(["10", "20"]);
  });
});
