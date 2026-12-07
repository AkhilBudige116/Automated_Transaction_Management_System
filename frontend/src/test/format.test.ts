import { cmpDec, fmtDate, money, monthBounds, parseAmount } from "../lib/format";

describe("money formatting", () => {
  it("formats INR with lakh grouping and keeps strings exact", () => {
    expect(money("1234567.50")).toBe("₹12,34,567.50");
    expect(money("460.00")).toBe("₹460.00");
    expect(money("0.10")).toBe("₹0.10");
  });
  it("never loses precision on large values", () => {
    expect(money("9007199254740993.99", "USD")).toBe("$9,007,199,254,740,993.99");
  });
  it("handles negatives, signs and empty values", () => {
    expect(money("-120.00")).toBe("−₹120.00");
    expect(money("5.00", "INR", { sign: true })).toBe("+₹5.00");
    expect(money(null)).toBe("—");
  });
});

describe("parseAmount", () => {
  it("normalises user input", () => {
    expect(parseAmount("₹ 1,200.5")).toBe("1200.50");
    expect(parseAmount("460")).toBe("460.00");
    expect(parseAmount("007.25")).toBe("7.25");
  });
  it("rejects invalid amounts", () => {
    for (const bad of ["", "abc", "1.234", "-5", "1e3", "1.2.3"]) expect(parseAmount(bad)).toBeNull();
  });
});

describe("helpers", () => {
  it("compares decimals without floats", () => {
    expect(cmpDec("0.10", "0.2")).toBe(-1);
    expect(cmpDec("100.00", "99.99")).toBe(1);
    expect(cmpDec("5.0", "5.00")).toBe(0);
  });
  it("formats dates and month bounds", () => {
    expect(fmtDate("2026-11-02")).toBe("02 Nov 2026");
    expect(monthBounds("2026-02")).toEqual({ from: "2026-02-01", to: "2026-02-28" });
  });
});
