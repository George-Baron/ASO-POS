import "fake-indexeddb/auto";
import { beforeEach, describe, expect, it } from "vitest";
import { newLine, sameLine, totals } from "./cart";
import { resetDb } from "./db";
import { allSales, enqueueSale } from "./queue";
import { findPackByScan, saveVariants, type Pack, type Variant } from "./store";

const carton: Pack = { id: 7, name: "Carton", code: "CTN", factor: "12.0000", barcode: "7001", default: false, price: "100.0000" };
const item: Variant = {
  id: 1, sku: "A", name: "", product_name: "Biscuit", unit: "PCS", kind: "goods", track_batches: false, track_expiry: false,
  is_active: true, barcodes: ["6001"], price: "10.0000", price_list_id: 1, allows_fraction: true, packs: [carton],
};

beforeEach(async () => { await resetDb(); });

describe("selling by pack at the till", () => {
  it("a pack line is priced and totalled per pack, not per piece", () => {
    const t = totals([newLine(item, "2", "0", "0", carton)]);
    expect(t.subtotal).toBe("200.0000");
  });

  it("a carton and a piece of the same item never merge into one line", () => {
    const piece = newLine(item);
    const box = newLine(item, "1", "0", "0", carton);
    expect(sameLine(piece, item)).toBe(true);
    expect(sameLine(piece, item, carton)).toBe(false);
    expect(sameLine(box, item, carton)).toBe(true);
    expect(sameLine(box, item)).toBe(false);
  });

  it("a pack with no price on its list must be keyed by the cashier, never guessed from the piece price", () => {
    const line = newLine(item, "1", "0", "0", { ...carton, price: null });
    expect(line.unitPrice).toBeNull();
    expect(() => totals([line])).toThrow(/price/);
  });

  it("scanning a pack barcode finds the pack; an ordinary barcode does not", async () => {
    await saveVariants([item]);
    expect((await findPackByScan("7001"))?.pack.name).toBe("Carton");
    expect(await findPackByScan("6001")).toBeNull();
    expect(await findPackByScan("")).toBeNull();
  });

  it("the queued sale carries the pack and the pack size the till saw, and plain lines carry neither", async () => {
    const sale = await enqueueSale({ cashier: 1, cart: [newLine(item, "2", "0", "0", carton), newLine(item, "3")], payments: [{ method: "cash", amount: "230.0000" }] });
    expect(sale.body.lines[0]).toMatchObject({ variant: 1, quantity: "2", unit_price: "100.0000", packaging: 7, factor: "12.0000" });
    expect("packaging" in sale.body.lines[1]).toBe(false);
    expect((await allSales()).length).toBe(1);
  });
});
