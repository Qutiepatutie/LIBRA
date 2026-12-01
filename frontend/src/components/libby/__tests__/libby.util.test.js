import { describe, it, expect } from "vitest";
import { statusLine, nextManilaMidnight } from "../libby.util.js";

describe("statusLine", () => {
  it("available", () => {
    expect(statusLine({ state: "available", available: 2, total: 3, earliest_due: null })).toBe("2 of 3 available");
  });
  it("all_out with a date", () => {
    expect(statusLine({ state: "all_out", available: 0, total: 2, earliest_due: "2026-12-03" })).toBe(
      "All out, back Dec 3"
    );
  });
  it("all_out without a date", () => {
    expect(statusLine({ state: "all_out", available: 0, total: 2, earliest_due: null })).toBe("All out");
  });
  it("all_requested and room_use", () => {
    expect(statusLine({ state: "all_requested" })).toBe("All requested, check back soon");
    expect(statusLine({ state: "room_use" })).toBe("Room use only");
  });
  it("unknown or missing -> empty string", () => {
    expect(statusLine({ state: "weird" })).toBe("");
    expect(statusLine(undefined)).toBe("");
  });
});

describe("nextManilaMidnight", () => {
  it("one second before Manila midnight", () => {
    expect(nextManilaMidnight(Date.parse("2026-12-01T15:59:59Z"))).toBe(Date.parse("2026-12-01T16:00:00Z"));
  });
  it("exactly at Manila midnight moves a day on", () => {
    expect(nextManilaMidnight(Date.parse("2026-12-01T16:00:00Z"))).toBe(Date.parse("2026-12-02T16:00:00Z"));
  });
});
