import "fake-indexeddb/auto";
import { beforeEach, describe, expect, it } from "vitest";
import { resetDb } from "./db";
import { pointsFor } from "./loyalty";
import { normalisePhone } from "./phone";
import { findCustomerByPhone, saveCustomers } from "./store";

beforeEach(async () => { await resetDb(); });

describe("loyalty on the till", () => {
  it("counts whole steps only, and nothing when the rule is off or missing", () => {
    expect(pointsFor("2050.0000", { earn_points: 1, per_amount: "100.0000" })).toBe(20);
    expect(pointsFor("99.9999", { earn_points: 5, per_amount: "100.0000" })).toBe(0);
    expect(pointsFor("250.0000", { earn_points: 3, per_amount: "100.0000" })).toBe(6);
    expect(pointsFor("500.0000", { earn_points: 0, per_amount: "0.0000" })).toBe(0);
    expect(pointsFor("500.0000", undefined)).toBe(0);
  });

  it("normalises phone numbers like the server", () => {
    expect(normalisePhone("0803 123 4567")).toBe("+2348031234567");
    expect(normalisePhone("8031234567")).toBe("+2348031234567");
    expect(normalisePhone("2348031234567")).toBe("+2348031234567");
    expect(normalisePhone("+44 20 7946 0958")).toBe("+442079460958");
    expect(normalisePhone("0044 20 7946 0958")).toBe("+442079460958");
    expect(normalisePhone("0803 123")).toBeNull();
    expect(normalisePhone("call me")).toBeNull();
    expect(normalisePhone("")).toBeNull();
  });

  it("finds a downloaded customer by the number in any format", async () => {
    await saveCustomers([{ id: 4, name: "Ada", phone: "+2348031234567" }], { earn_points: 1, per_amount: "100.0000" });
    expect((await findCustomerByPhone("0803 123 4567"))?.name).toBe("Ada");
    expect(await findCustomerByPhone("0803 000 0000")).toBeUndefined();
  });
});
