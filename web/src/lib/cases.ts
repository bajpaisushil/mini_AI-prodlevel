import type { Schemas } from "@/api/client";

type Case = Schemas["Case"];
type Lists = "facts" | "must_include" | "must_not_include";
export type CaseForm = Omit<Case, Lists> & Record<Lists, string>;

const lines = (text: string) => text.split("\n").map((line) => line.trim()).filter(Boolean);
const split = (text: string, separator: string) => text.split(separator).map((part) => part.trim()).filter(Boolean);

/** Stands for a line break inside a quote, because every line of the form is a quote of its own. */
const BREAK = "⏎";

/** Lists become lines of text, which are far quicker to edit than nested fields. */
export function toForm(each: Case): CaseForm {
  return {
    ...each,
    facts: each.facts.map((places) => places.map((quote) => `${quote.document}: ${quote.quote.replaceAll("\n", BREAK)}`).join(" || ")).join("\n"),
    must_include: each.must_include.map((options) => options.join(" | ")).join("\n"),
    must_not_include: each.must_not_include.join("\n"),
  };
}

export function fromForm(form: CaseForm): Case {
  return {
    ...form,
    id: form.id.trim(),
    question: form.question.trim(),
    reference: form.reference.trim(),
    facts: lines(form.facts).map((line) =>
      split(line, "||").map((place) => {
        const colon = place.indexOf(":");
        if (colon < 1) throw new Error(`Write the evidence as "file: exact words". This has no file: ${place}`);
        return { document: place.slice(0, colon).trim(), quote: place.slice(colon + 1).trim().replaceAll(BREAK, "\n") };
      })),
    must_include: lines(form.must_include).map((line) => split(line, "|")),
    must_not_include: lines(form.must_not_include),
  };
}
