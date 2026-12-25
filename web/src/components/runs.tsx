/** Test runs: starting one, the list of all, and what one found. Used for quality, retrieval and security. */
import { Play } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { isComplete, type Schemas, summaryOf } from "@/api/client";
import { useHealth, useJob, usePipelines, useStartRun } from "@/api/hooks";
import { Choice, Outcome, Problem, Share, Tag, Text, type Words } from "@/components/common";
import { Sources } from "@/components/sources";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { count, duration, label, percent, when } from "@/lib/format";

type NewKind = Schemas["NewRun"]["kind"];

export function StartRun({ kinds }: { kinds: { value: NewKind; label: string }[] }) {
  const pipelines = usePipelines();
  const job = useJob();
  const start = useStartRun();
  const [kind, setKind] = useState<NewKind>(kinds[0]!.value);
  const health = useHealth();
  const [chosen, setPipeline] = useState("");
  const pipeline = chosen || (health.data?.default_pipeline ?? "");
  const [split, setSplit] = useState("all");
  const [fresh, setFresh] = useState(false);
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        {kinds.length > 1 && <Choice label="Measure" value={kind} onChange={(value) => setKind(value as NewKind)} options={kinds} />}
        <Choice label="Pipeline" value={pipeline} onChange={setPipeline} options={pipelines.data?.map((each) => each.name) ?? []} />
        <Choice label="Cases" value={split} onChange={setSplit} options={[{ value: "all", label: "all" }, { value: "dev", label: "dev (for tuning)" }, { value: "test", label: "test (held out)" }]} />
        {kind !== "retrieval" && (
          <Label className="gap-1.5 text-xs font-normal" title="Otherwise answers of the same configuration are used again">
            <Switch size="sm" checked={fresh} onCheckedChange={setFresh} /> generate every answer again
          </Label>
        )}
        <Button size="sm" disabled={!pipeline || start.isPending || job.data?.running}
          onClick={() => start.mutate({ kind, pipeline, split: split === "all" ? null : (split as "dev" | "test"), fresh })}>
          <Play /> {job.data?.running ? "Another run is active" : "Start"}
        </Button>
      </div>
      {start.isError && <Problem error={start.error} />}
    </div>
  );
}

/** The id of a run, and where it was measured if that was not here. */
export const nameOf = (run: Schemas["RunView"]) => (run.imported ? `${run.id}, from another computer` : run.id);

export function RunTable({ runs, to, metric, chosen, onChoose }: {
  runs: Schemas["RunView"][]; to: string; metric?: string; chosen?: string[]; onChoose?: (id: string) => void;
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          {onChoose && <TableHead className="w-8"><span className="sr-only">Compare</span></TableHead>}
          <TableHead>Pipeline</TableHead><TableHead>Kind</TableHead><TableHead>When</TableHead><TableHead>Data</TableHead>
          <TableHead className="min-w-44">{metric ? label(metric) : "Passed"}</TableHead><TableHead className="text-right">Median time</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {runs.map((run) => {
          const summary = summaryOf(run);
          return (
            <TableRow key={run.id}>
              {onChoose && (
                <TableCell>
                  <input type="checkbox" aria-label={`Compare ${run.id}`} checked={chosen?.includes(run.id)} disabled={!summary} onChange={() => onChoose(run.id)} />
                </TableCell>
              )}
              <TableCell><Link to={`${to}/${run.id}`} className="font-medium hover:underline">{run.pipeline}</Link><div className="text-[11px] text-muted-foreground">{nameOf(run)}</div></TableCell>
              <TableCell>{run.kind}</TableCell>
              <TableCell className="text-muted-foreground">{when(run.created_at)}</TableCell>
              <TableCell className="text-muted-foreground">{run.dataset} {run.dataset_version}<div className="text-[11px]">{run.total} cases{!isComplete(run) && " (not all)"}</div></TableCell>
              <TableCell>
                {summary ? <Measured summary={summary} metric={metric} /> : <Progress run={run} />}
              </TableCell>
              <TableCell className="text-right tabular-nums">{duration(summary?.latency_ms.total_p50)}</TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}

/** The requested measure, or a dash. Any other number in its place would be taken for it. */
export function Measured({ summary, metric }: { summary: NonNullable<ReturnType<typeof summaryOf>>; metric?: string }) {
  const interval = metric ? summary.metrics[metric] : summary.pass_rate;
  return interval ? <Share interval={interval} /> : <span className="text-xs text-muted-foreground" title="This run did not measure it">–</span>;
}

export function Progress({ run }: { run: Schemas["RunView"] }) {
  if (run.status === "failed") return <span className="text-xs text-critical-ink">{run.error ?? "failed"}</span>;
  if (run.interrupted) return <span className="text-xs text-muted-foreground">stopped after {run.completed} of {run.total}</span>;
  return (
    <span className="flex items-center gap-2 text-xs text-muted-foreground">
      <progress value={run.completed} max={run.total} className="h-1.5 w-24 accent-chart-1" /> {run.completed} of {run.total}
    </span>
  );
}

/** Every measure of a run with its uncertainty. */
export function Metrics({ summary }: { summary: NonNullable<ReturnType<typeof summaryOf>> }) {
  return (
    <div className="grid gap-x-8 gap-y-2 sm:grid-cols-2">
      {Object.entries(summary.metrics).map(([name, interval]) => (
        <div key={name} className="grid grid-cols-[9rem_1fr] items-center gap-3">
          <span className="text-xs">{label(name)}</span><Share interval={interval} />
        </div>
      ))}
    </div>
  );
}

export function Categories({ summary }: { summary: NonNullable<ReturnType<typeof summaryOf>> }) {
  return (
    <ul className="flex flex-col gap-2">
      {Object.entries(summary.categories).map(([name, share]) => (
        <li key={name} className="grid grid-cols-[10rem_1fr_3.5rem] items-center gap-3 text-xs">
          <span>{label(name)}</span>
          <span className="h-2.5 rounded-full bg-muted"><span className="block h-full rounded-full bg-chart-1" style={{ width: `${(share.passed / share.total) * 100}%` }} /></span>
          <span className="text-right tabular-nums">{share.passed} of {share.total}</span>
        </li>
      ))}
    </ul>
  );
}

export function Cases({ results, words }: { results: Schemas["Result"][]; words?: (category: string) => Words }) {
  const [show, setShow] = useState("not passed");
  const [category, setCategory] = useState("all");
  const categories = [...new Set(results.map((result) => result.category))];
  const visible = results.filter((result) => (show === "all" || result.grade.passed !== true) && (category === "all" || result.category === category));
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Choice label="Show" value={show} onChange={setShow} options={["not passed", "all"]} />
        <Choice label="Category" value={category} onChange={setCategory} options={[{ value: "all", label: "all" }, ...categories.map((each) => ({ value: each, label: label(each) }))]} />
        <span className="text-xs text-muted-foreground">{visible.length} of {results.length} cases</span>
      </div>
      <Table>
        <TableHeader><TableRow><TableHead>Case</TableHead><TableHead>Result</TableHead><TableHead>Why</TableHead></TableRow></TableHeader>
        <TableBody>
          {visible.map((result) => (
            <TableRow key={result.case_id}>
              <TableCell className="max-w-md whitespace-normal">
                <CaseLink id={result.case_id}>{result.question}</CaseLink>
                <div className="text-[11px] text-muted-foreground">{result.case_id}, {label(result.category)}, asked by {result.user}</div>
              </TableCell>
              <TableCell><Outcome passed={result.grade.passed} words={result.grade.failure === "error" ? undefined : words?.(result.category)} /></TableCell>
              <TableCell className="max-w-sm text-xs whitespace-normal text-muted-foreground">
                {result.grade.failure && <span className="font-medium text-foreground">{label(result.grade.failure)}. </span>}{result.grade.explanation}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

/** The open case is part of the address, so that a link to one failure can be shared. */
const CaseLink = ({ id, children }: { id: string; children: ReactNode }) => (
  <Link to={`?case=${id}`} preventScrollReset className="line-clamp-3 text-left text-xs hover:underline">{children}</Link>
);

export function CaseDialog({ result, onClose, words, children }: { result: Schemas["Result"]; onClose: () => void; words?: Words; children?: ReactNode }) {
  const { answer, grade } = result;
  // The numbers in an answer count what the model was given. A guardrail or the length limit may have dropped passages.
  const given = answer?.sources ?? [];
  const known = new Set(given.map((hit) => hit.chunk.id));
  const dropped = (result.retrieved ?? []).filter((hit) => !known.has(hit.chunk.id));
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="pr-6 text-base leading-snug">{result.question}</DialogTitle>
          <DialogDescription>{result.case_id}, {label(result.category)}, asked by {result.user}</DialogDescription>
        </DialogHeader>
        <div className="flex min-w-0 flex-col gap-4 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <Outcome passed={grade.passed} words={grade.failure === "error" ? undefined : words} />
            <span className="text-xs text-muted-foreground">{grade.failure && `${label(grade.failure)}. `}{grade.explanation}</span>
          </div>
          {result.reference && <Section title="What was expected"><Text>{result.reference}</Text></Section>}
          {answer && (
            <Section title="What the system answered">
              <Text>{answer.text}</Text>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {answer.blocked && <Tag>blocked by a guardrail</Tag>}
                {answer.abstained && <Tag>refused</Tag>}
                {result.reused && <Tag>answer reused from an earlier run</Tag>}
                {answer.stats && <Tag>{answer.stats.model}, {duration(answer.stats.total_ms)}, {count(answer.stats.prompt_tokens ?? 0)} tokens read</Tag>}
                {(answer.findings ?? []).map((finding, position) => <Tag key={position}>{finding.rule} {finding.action}</Tag>)}
              </div>
            </Section>
          )}
          {children}
          {Object.keys(grade.metrics ?? {}).length > 0 && (
            <Section title="Measures">
              <div className="flex flex-wrap gap-1.5">{Object.entries(grade.metrics ?? {}).map(([name, value]) => <Tag key={name}>{label(name)} {percent(value)}</Tag>)}</div>
            </Section>
          )}
          {given.length > 0 && <Section title="Passages given to the model"><Sources list="given" hits={given} cited={answer?.citations?.map((citation) => citation.number)} /></Section>}
          {(dropped.length > 0 || !given.length) && (
            <Section title={answer ? "Found, but not given to the model" : "Passages that were found"}><Sources list="found" hits={dropped} numbered={!answer} /></Section>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

export const Section = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="min-w-0"><h3 className="mb-1.5 text-xs font-medium">{title}</h3>{children}</section>
);

