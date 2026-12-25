import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { api, data, type Schemas } from "@/api/client";
import { usePipelines } from "@/api/hooks";
import { Choice, Empty, Loaded, Page, Panel, Problem, Stat, Stats, Tag } from "@/components/common";
import { RecordedQuestions } from "@/components/recorded";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { count, duration, label, percent } from "@/lib/format";

export default function Router() {
  const [policy, setPolicy] = useState("by_weakness");
  const query = useQuery({ queryKey: ["routing", policy], placeholderData: keepPreviousData, queryFn: () => data(api.GET("/api/routing", { params: { query: { policy } } })) });
  return (
    <Page title="Model router" about="Easy questions go to a small, fast model, the rest to a larger one. The rules are visible, and the evaluation below shows whether they are better than guessing.">
      <Explain />
      <Loaded query={query}>
        {({ policies, registry, report, problem }) => <>
          {report ? <Report report={report} policy={<Choice label="Policy" value={policy} onChange={setPolicy} options={Object.keys(policies)} />} /> : <Panel title="Is it worth it?"><Empty>{problem}</Empty></Panel>}
          {Object.entries(policies).map(([name, policy]) => <Policy key={name} name={name} policy={policy} />)}
          <Panel title="Models" about="Speeds were measured with lab bench. They depend on the computer.">
            <Table>
              <TableHeader><TableRow><TableHead>Model</TableHead><TableHead className="text-right">Needs memory</TableHead><TableHead className="text-right">Reads</TableHead><TableHead className="text-right">Writes</TableHead></TableRow></TableHeader>
              <TableBody>
                {Object.entries(registry.generators).map(([name, spec]) => (
                  <TableRow key={name}>
                    <TableCell className="text-xs">{name}</TableCell>
                    <TableCell className="text-right text-xs">{spec.min_ram_gb} GB</TableCell>
                    <TableCell className="text-right text-xs tabular-nums">{spec.prompt_tokens_per_s ? `${count(spec.prompt_tokens_per_s)} tokens/s` : "not measured"}</TableCell>
                    <TableCell className="text-right text-xs tabular-nums">{spec.output_tokens_per_s ? `${count(spec.output_tokens_per_s)} tokens/s` : "not measured"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Panel>
        </>}
      </Loaded>
    </Page>
  );
}

function Explain() {
  const pipelines = usePipelines();
  const routed = pipelines.data?.filter((pipeline) => pipeline.routing).map((pipeline) => pipeline.name) ?? [];
  const [question, setQuestion] = useState("");
  const [pipeline, setPipeline] = useState("routed");
  const explain = useMutation({ mutationFn: () => data(api.POST("/api/routing/explain", { body: { question, pipeline } })) });
  return (
    <Panel title="Which model would answer?" about="Searches the documents and applies the rules. Nothing is generated.">
      <form className="flex flex-wrap gap-2" onSubmit={(event) => { event.preventDefault(); explain.mutate(); }}>
        <Input value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="Type a question" aria-label="Question" className="min-w-64 flex-1" />
        {routed.length > 1 && <Choice label="Pipeline" value={pipeline} onChange={setPipeline} options={routed} />}
        <Button type="submit" disabled={!question.trim() || explain.isPending}>Explain</Button>
        <RecordedQuestions value={question} onChoose={setQuestion} />
      </form>
      {explain.isError && <div className="mt-3"><Problem error={explain.error} /></div>}
      {explain.data && (
        <div className="mt-4 flex flex-col gap-2 text-xs">
          <p><b className="text-sm font-semibold">{explain.data.route.model}</b></p>
          <p>{explain.data.route.reason}</p>
          <div className="flex flex-wrap gap-1.5">{Object.entries(explain.data.route.signals ?? {}).map(([name, value]) => <Tag key={name}>{label(name)} {Number.isInteger(value) ? count(value) : value.toFixed(2)}</Tag>)}</div>
        </div>
      )}
    </Panel>
  );
}

function Report({ report, policy }: { report: Schemas["RoutingReport"]; policy: ReactNode }) {
  return (
    <Panel title="Is it worth it?" action={policy} about={`Both models answered every golden question, so each strategy can be scored exactly. Small: ${report.small}. Large: ${report.large}.`}>
      <div className="flex flex-col gap-4">
        <Table>
          <TableHeader><TableRow><TableHead>Strategy</TableHead><TableHead className="text-right">Correct</TableHead><TableHead className="text-right">Average time</TableHead><TableHead className="text-right">Sent to the small model</TableHead></TableRow></TableHeader>
          <TableBody>
            {report.strategies.map((each) => (
              <TableRow key={each.name}>
                <TableCell className="text-xs">{each.name}</TableCell>
                <TableCell className="text-right text-xs tabular-nums">{Number.isInteger(each.passed) ? each.passed : each.passed.toFixed(1)} of {each.total}</TableCell>
                <TableCell className="text-right text-xs tabular-nums">{duration(each.mean_ms)}</TableCell>
                <TableCell className="text-right text-xs tabular-nums">{percent(each.small_share)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        <Stats>
          <Stat name="Questions that decide" value={report.decisive} note="only one of the two models was right" />
          <Stat name="Decided correctly" value={report.accuracy ? percent(report.accuracy.value) : "–"} note={report.accuracy ? `${report.decided_right} of ${report.decisive}, 95% interval ${percent(report.accuracy.low)} to ${percent(report.accuracy.high)}` : undefined} />
          <Stat name="Wrongly sent to the small model" value={report.wrongly_small.length} note={report.wrongly_small.join(", ") || "none"} />
        </Stats>
        <p className="text-xs text-muted-foreground">
          Only questions that one model gets right and the other gets wrong can show whether a router decides well. &quot;Best possible&quot; knows the results in advance and is the limit for any policy.
        </p>
      </div>
    </Panel>
  );
}

const LIMITS: [keyof Schemas["Rule"], string][] = [
  ["max_words", "words in the question, at most"], ["min_top_score", "similarity of the best passage, at least"], ["max_documents", "different documents, at most"],
  ["max_numbers", "numbers in the question, at most"], ["max_versions", "versions of the same document, at most"],
  ["none_of", "none of these words"], ["min_saving_s", "seconds saved, at least"],
];

function Policy({ name, policy }: { name: string; policy: Schemas["RoutingPolicy"] }) {
  return (
    <Panel title={`Policy ${name}`} about={policy.description}>
      <ol className="flex flex-col gap-3">
        {policy.rules.map((rule) => (
          <li key={rule.name} className="text-xs">
            <span className="font-medium">{rule.name}</span> → {rule.model}
            <ul className="mt-1 text-muted-foreground">
              {LIMITS.filter(([key]) => { const value = rule[key]; return value != null && !(Array.isArray(value) && !value.length); }).map(([key, text]) => <li key={key}>{text}: {[rule[key]].flat().join(", ")}</li>)}
            </ul>
          </li>
        ))}
      </ol>
      <p className="mt-3 text-xs text-muted-foreground">The first rule whose conditions all hold decides. If none does, the pipeline&apos;s own model answers. If a model fails before its first word, the other one takes over.</p>
    </Panel>
  );
}
