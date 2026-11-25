import { describe, expect, it } from "vitest";
import { addTender, remaining, settle, type Tender } from "./tender";

const add = (t: Tender[], method: "cash" | "card" | "transfer", amount: string, reference = "") => addTender("100.0000", t, { method, amount, reference });

describe("tender", () => {
  it("cash over the total gives change and is recorded net", () => {
    const t = add([], "cash", "120");
    expect(remaining("100", t)).toBe(0n);
    expect(settle("100.0000", t)).toEqual({ payments: [{ method: "cash", amount: "100.0000" }], change: "20.0000" });
  });
  it("split card + cash: card is exact, cash covers the rest with change", () => {
    let t = add([], "card", "60.5", "AUTH77");
    expect(remaining("100", t)).toBe(395_000n);
    t = add(t, "cash", "50");
    expect(settle("100.0000", t)).toEqual({ payments: [{ method: "cash", amount: "39.5000" }, { method: "card", amount: "60.5000", reference: "AUTH77" }], change: "10.5000" });
  });
  it("card and transfer cannot overpay, and a paid sale takes nothing more", () => {
    expect(() => add([], "card", "100.0001")).toThrow(/Only cash gives change/);
    const t = add([], "transfer", "100", "REF1");
    expect(() => add(t, "cash", "5")).toThrow(/already fully paid/);
    expect(settle("100.0000", t).change).toBe("0.0000");
  });
  it("rejects bad amounts and an unpaid settle", () => {
    for (const a of ["", "0", "-5", "abc", "1.00001"]) expect(() => add([], "cash", a)).toThrow();
    expect(() => settle("100.0000", add([], "cash", "40"))).toThrow(/not fully paid/);
    expect(() => settle("100.0000", [])).toThrow();
  });
  it("exact cash records the full amount with zero change", () => {
    expect(settle("100.0000", add([], "cash", "100"))).toEqual({ payments: [{ method: "cash", amount: "100.0000" }], change: "0.0000" });
  });
});
