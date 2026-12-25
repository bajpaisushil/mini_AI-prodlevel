import { describe, expect, it } from "vitest";
import { duration, label, percent, pieces } from "./format";

describe("format", () => {
  it("picks a readable unit", () => {
    expect([duration(0.2), duration(83.4), duration(5512), duration(83_000), duration(null)]).toEqual([
      "<1 ms", "83 ms", "5.5 s", "1 min 23 s", "–",
    ]);
    expect([duration(59_940), duration(59_960), duration(119_700)]).toEqual(["59.9 s", "1 min 0 s", "2 min 0 s"]);
    expect(percent(0.857)).toBe("86%");
  });

  it("names metrics by library", () => {
    expect([label("missing_refusal"), label("ragas.faithfulness")]).toEqual(["missing refusal", "faithfulness (ragas)"]);
  });

  it("finds references without losing any text", () => {
    expect(pieces("58 euros [1], or 52 [2, 3].")).toEqual([
      { text: "58 euros " }, { text: "1", source: 1 }, { text: ", or 52 " },
      { text: "2", source: 2 }, { text: "3", source: 3 }, { text: "." },
    ]);
    expect(pieces("[link](x) and [a]")).toEqual([{ text: "[link](x) and [a]" }]);
  });
});
