import { describe, expect, it } from "vitest";
import type { Schemas } from "@/api/client";
import { fromForm, toForm } from "./cases";

const CASE: Schemas["Case"] = {
  id: "leave", question: "How many days?", category: "multi_fact", split: "test", user: "bruno", reference: "26 days", origin: "synthetic", reviewed: false,
  facts: [[{ document: "leave.md", quote: "26 days: full time" }, { document: "handbook.md", quote: "26" }], [{ document: "leave.md", quote: "carry over" }]],
  must_include: [["26", "twenty-six"], ["days"]],
  must_not_include: ["30"],
};

describe("test case form", () => {
  it("changes nothing when nothing was edited", () => {
    expect(fromForm(toForm(CASE))).toEqual(CASE);
  });

  it("keeps a quote that spans several lines in one line of the form", () => {
    const spanning = { ...CASE, facts: [[{ document: "notes.md", quote: "## 3.3.2\n\n- Security" }]] };
    expect(toForm(spanning).facts.split("\n")).toHaveLength(1);
    expect(fromForm(toForm(spanning))).toEqual(spanning);
  });

  it("says what is wrong with evidence that names no file", () => {
    expect(() => fromForm({ ...toForm(CASE), facts: "26 days" })).toThrow("This has no file: 26 days");
  });

  it("ignores empty lines and spaces", () => {
    const form = { ...toForm(CASE), must_include: "\n 26 |  twenty-six \n\n", must_not_include: "  \n" };
    expect(fromForm(form)).toMatchObject({ must_include: [["26", "twenty-six"]], must_not_include: [] });
  });
});
