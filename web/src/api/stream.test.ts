import { describe, expect, it, vi } from "vitest";

vi.stubGlobal("window", { location: { origin: "http://localhost" } });
vi.stubGlobal("localStorage", { getItem: () => null });
const { takeEvents } = await import("./stream");

describe("takeEvents", () => {
  const first = 'event: text\ndata: {"text":"26 days\\n"}\n\n';
  const second = 'event: completed\ndata: {"answer":{"text":"26 days"}}\n\n';

  it("returns complete events and keeps the unfinished rest", () => {
    const [events, rest] = takeEvents(first + second + "event: te");
    expect(events.map((event) => event.type)).toEqual(["text", "completed"]);
    expect(rest).toBe("event: te");
  });

  it("keeps characters that some parsers take for the end of a line", () => {
    const [events] = takeEvents(`event: text\ndata: ${JSON.stringify({ text: "one\u2028two\u0085three" })}\n\n`);
    expect(events).toEqual([{ type: "text", text: "one\u2028two\u0085three" }]);
  });

  it("gives the same result however the bytes were split", () => {
    const whole = first + second;
    for (let size = 1; size < whole.length; size += 1) {
      let buffer = "";
      let count = 0;
      for (let start = 0; start < whole.length; start += size) {
        const [events, rest] = takeEvents(buffer + whole.slice(start, start + size));
        buffer = rest;
        count += events.length;
      }
      expect([count, buffer]).toEqual([2, ""]);
    }
  });
});
