import { label, money, trimDecimal } from "./format";

describe("number formatting keeps the server's exact digits", () => {
  it("trims trailing zeros without rounding", () => {
    expect(trimDecimal("10.0000")).toBe("10");
    expect(trimDecimal("12.5000")).toBe("12.5");
    expect(trimDecimal("0.0001")).toBe("0.0001");
    expect(trimDecimal("-3.1000")).toBe("-3.1");
    expect(trimDecimal("12345678901234567.8900")).toBe("12345678901234567.89");
  });
  it("shows a dash for missing values", () => {
    expect(trimDecimal(null)).toBe("—");
    expect(money(undefined)).toBe("—");
    expect(money("")).toBe("—");
  });
  it("groups money and keeps at least two decimals", () => {
    expect(money("1234567.5000")).toBe("1,234,567.50");
    expect(money("100.0000")).toBe("100.00");
    expect(money("-1500.1234")).toBe("-1,500.1234");
  });
  it("labels codes", () => expect(label("pending_approval")).toBe("Pending approval"));
});
