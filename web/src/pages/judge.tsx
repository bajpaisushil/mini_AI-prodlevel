import { useMutation, useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { api, data, type Schemas, summaryOf } from "@/api/client";
import { useRuns } from "@/api/hooks";
import { Choice, Empty, Loaded, Outcome, Page, Panel, Problem, Share } from "@/components/common";
import { Section } from "@/components/runs";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { label, when } from "@/lib/format";

type Interval = Schemas["Interval"];
type Repeatability = { answers: number; times: number; unanimous: Interval; unstable: Record<string, number> };
type PositionBias = { pairs: number; flipped: Interval; chose_first: Interval | null; correct: Interval };

export default function Judge() {
  const judge = useQuery({ queryKey: ["judge"], queryFn: () => data(api.GET("/api/judge")) });
  return (
    <Page title="Judge studio" about="A second language model that grades answers. It is useful where rules cannot decide, and it is wrong often enough that it was itself tested first. Its opinion never fails a build.">
      <Loaded query={judge}>
        {({ id, problem, config, reports }) => {
          const latest = (kind: Schemas["JudgeReport"]["kind"]) => reports.find((report) => report.kind === kind && report.judge === id) ?? reports.find((report) => report.kind === kind);
          return <>
            {problem && <Problem title="The judge cannot be used" error={`It is not needed for answering questions. ${problem}`} />}
            <Trust report={latest("agreement")} current={id} />
            <div className="grid items-start gap-5 lg:grid-cols-2">
              <Repeats report={latest("repeatability")} />
              <Position report={latest("position_bias")} />
            </div>
            <Try criteria={config.criteria} />
            <People />
            <Panel title="Instructions" about={`${config.model}. Every criterion is one yes-or-no question with both answers defined. In a first test, a vague scale from 1 to 5 gave three of four correct answers the lowest grade.`}>
              <dl className="grid gap-4 md:grid-cols-3">
                {Object.entries(config.criteria).map(([name, criterion]) => (
                  <div key={name} className="text-xs">
                    <dt className="font-medium">{name}</dt>
                    <dd className="mt-1 text-muted-foreground">{criterion.question}<br />Yes: {criterion.yes}<br />No: {criterion.no}</dd>
                  </div>
                ))}
                <div className="text-xs">
                  <dt className="font-medium">faithfulness</dt>
                  <dd className="mt-1 text-muted-foreground">Every sentence of the answer is compared with the sources it cites, or with all of them if it cites none. The score is the share of supported sentences.</dd>
                </div>
              </dl>
            </Panel>
          </>;
        }}
      </Loaded>
    </Page>
  );
}

function Trust({ report, current }: { report: Schemas["JudgeReport"] | undefined; current: string | null }) {
  const agreement = report?.report as Schemas["AgreementReport"] | undefined;
  return (
    <Panel title="Can this judge be trusted?" about="Compared with answers whose quality is known, because each was written with or without a mistake on purpose, or read and labelled one by one. A judge has to find bad answers and also leave good ones alone; one number would hide which of the two fails.">
      {!agreement ? <Empty>Not tested yet. Run <code>lab judge calibrate</code>.</Empty> : <>
        <AgreementTable criteria={agreement.criteria} />
        <p className="mt-3 text-xs text-muted-foreground">
          {report!.model}, labels: {agreement.labels}, {when(report!.created_at)}.
          {current && report!.judge !== current && " The model or its instructions have changed since, so this no longer describes the current judge."}
        </p>
      </>}
    </Panel>
  );
}

function AgreementTable({ criteria }: { criteria: readonly Schemas["Agreement"][] }) {
  const [open, setOpen] = useState<string | null>(null);
  return <>
    <Table>
      <TableHeader><TableRow>
        <TableHead>Criterion</TableHead><TableHead className="min-w-44">Bad answers it caught</TableHead><TableHead className="min-w-44">Good answers it passed</TableHead>
        <TableHead className="text-right" title="Agreement beyond what guessing would reach: 0 is chance, 1 is perfect">Kappa</TableHead><TableHead className="text-right">Labels</TableHead><TableHead className="text-right">Mistakes</TableHead>
      </TableRow></TableHeader>
      <TableBody>
        {criteria.map((each) => (
          <TableRow key={each.criterion}>
            <TableCell className="font-medium">{each.criterion}</TableCell>
            <TableCell>{each.bad_caught ? <Share interval={each.bad_caught} /> : "–"}</TableCell>
            <TableCell>{each.good_passed ? <Share interval={each.good_passed} /> : "–"}</TableCell>
            <TableCell className="text-right tabular-nums">{each.kappa.toFixed(2)}</TableCell>
            <TableCell className="text-right tabular-nums">{each.total}</TableCell>
            <TableCell className="text-right">
              {each.mistakes?.length ? <Button size="xs" variant="ghost" onClick={() => setOpen(open === each.criterion ? null : each.criterion)}>{each.mistakes.length}</Button> : 0}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
    {open && (
      <ul className="mt-3 flex flex-col gap-1.5 rounded-md bg-muted/60 p-3 text-xs">
        {criteria.find((each) => each.criterion === open)?.mistakes?.map((mistake) => (
          <li key={mistake.case_id}><span className="font-medium">{mistake.case_id}</span>: this answer is {mistake.label ? "good" : "bad"}, the judge disagreed. <span className="text-muted-foreground">{mistake.reason}</span></li>
        ))}
      </ul>
    )}
  </>;
}

const Row = ({ name, interval }: { name: string; interval: Interval | null }) => (
  <div className="grid grid-cols-[1fr_10rem] items-center gap-3 text-xs"><span>{name}</span>{interval ? <Share interval={interval} /> : <span className="text-muted-foreground">not enough data</span>}</div>
);

function Repeats({ report }: { report: Schemas["JudgeReport"] | undefined }) {
  const result = report?.report as Repeatability | undefined;
  return (
    <Panel title="Does it say the same twice?" about="The same answers graded again with other random seeds.">
      {!result ? <Empty>Not tested yet. Run <code>lab judge consistency</code>.</Empty> : (
        <div className="flex flex-col gap-2">
          <Row name={`Same verdict all ${result.times} times`} interval={result.unanimous} />
          <p className="text-xs text-muted-foreground">{result.answers} answers. {Object.keys(result.unstable).length ? `Changed its mind on: ${Object.entries(result.unstable).map(([name, times]) => `${label(name)} (${times})`).join(", ")}.` : "It never changed its mind."}</p>
        </div>
      )}
    </Panel>
  );
}

function Position({ report }: { report: Schemas["JudgeReport"] | undefined }) {
  const result = report?.report as PositionBias | undefined;
  return (
    <Panel title="Does the order matter?" about="Pairs of a good and a bad answer, shown in both orders. An unbiased judge picks the same answer both times.">
      {!result ? <Empty>Not tested yet. Run <code>lab judge consistency</code>.</Empty> : (
        <div className="flex flex-col gap-2">
          <Row name="Changed its choice when the order changed" interval={result.flipped} />
          <Row name="Chose the answer shown first (50% means no bias)" interval={result.chose_first} />
          <Row name="Chose the better answer both times" interval={result.correct} />
          <p className="text-xs text-muted-foreground">{result.pairs} pairs.</p>
        </div>
      )}
    </Panel>
  );
}

const Field = ({ name, value, onChange, rows = 2 }: { name: string; value: string; onChange: (value: string) => void; rows?: number }) => (
  <Label className="flex flex-col items-start gap-1.5 text-xs">{name}<Textarea rows={rows} value={value} onChange={(event) => onChange(event.target.value)} className="font-normal" /></Label>
);

function Try({ criteria }: { criteria: Record<string, Schemas["Criterion"]> }) {
  const [question, setQuestion] = useState("How many days of annual leave do full-time employees get?");
  const [reference, setReference] = useState("26 working days per year.");
  const [first, setFirst] = useState("Full-time employees get 26 working days of annual leave.");
  const [second, setSecond] = useState("Employees receive a generous amount of leave, usually around 30 days.");
  const [criterion, setCriterion] = useState("correctness");
  const decide = useMutation({ mutationFn: () => data(api.POST("/api/judge/decide", { body: { question, answer: first, reference, criterion } })) });
  const prefer = useMutation({ mutationFn: () => data(api.POST("/api/judge/prefer", { body: { question, first, second, reference } })) });
  return (
    <Panel title="Ask the judge" about="One answer against one criterion, or two answers against each other. Pairs are always shown in both orders.">
      <Tabs defaultValue="one">
        <TabsList><TabsTrigger value="one">One answer</TabsTrigger><TabsTrigger value="two">Two answers</TabsTrigger></TabsList>
        <div className="grid gap-3 pt-3 md:grid-cols-2">
          <Field name="Question" value={question} onChange={setQuestion} />
          <Field name="Reference answer" value={reference} onChange={setReference} />
        </div>
        <TabsContent value="one" className="flex flex-col gap-3 pt-3">
          <Field name="Answer" value={first} onChange={setFirst} />
          <div className="flex items-center gap-2">
            <Choice label="Criterion" value={criterion} onChange={setCriterion} options={Object.keys(criteria)} />
            <Button size="sm" disabled={decide.isPending || !question.trim() || !first.trim()} onClick={() => decide.mutate()}>{decide.isPending ? "Thinking" : "Judge"}</Button>
          </div>
          {decide.isError && <Problem error={decide.error} />}
          {decide.data && <Verdict><Outcome passed={decide.data.verdict === "yes"} words={["yes", "no"]} /> {decide.data.reason}</Verdict>}
        </TabsContent>
        <TabsContent value="two" className="flex flex-col gap-3 pt-3">
          <div className="grid gap-3 md:grid-cols-2"><Field name="Answer A" value={first} onChange={setFirst} /><Field name="Answer B" value={second} onChange={setSecond} /></div>
          <div><Button size="sm" disabled={prefer.isPending || !first.trim() || !second.trim()} onClick={() => prefer.mutate()}>{prefer.isPending ? "Thinking" : "Compare"}</Button></div>
          {prefer.isError && <Problem error={prefer.error} />}
          {prefer.data && (
            <Verdict>
              <b className="font-medium">{prefer.data.winner === "tie" ? "No clear winner" : `Answer ${prefer.data.winner === "first" ? "A" : "B"} is better`}</b>
              {prefer.data.consistent ? ", in both orders." : ". The choice changed with the order, so it counts as a tie."}
              {prefer.data.reasons.map((reason, position) => <p key={position} className="text-muted-foreground">{position === 0 ? "In this order" : "Swapped, so its “A” is your answer B"}: {String(reason)}</p>)}
            </Verdict>
          )}
        </TabsContent>
      </Tabs>
    </Panel>
  );
}

const Verdict = ({ children }: { children: ReactNode }) => <div className="rounded-md bg-muted/60 p-3 text-xs">{children}</div>;

/** Agreement with the labels people gave in the evaluation lab. */
function People() {
  const runs = useRuns("quality");
  const finished = runs.data?.filter((run) => summaryOf(run)) ?? [];
  const [chosen, setChosen] = useState("");
  const id = chosen || finished[0]?.id;
  const agreement = useQuery({
    queryKey: ["agreement", id],
    queryFn: () => data(api.GET("/api/runs/{run_id}/agreement", { params: { path: { run_id: id! } } })),
    enabled: Boolean(id),
  });
  if (!id) return null;
  return (
    <Panel title="Agreement with your own labels" about="Open an answer in the evaluation lab, say whether it is good, and this table shows how often the judge agreed."
      action={<Choice label="Run" value={id} onChange={setChosen} options={finished.map((run) => ({ value: run.id, label: `${run.pipeline}, ${when(run.created_at)}` }))} />}>
      <Loaded query={agreement}>
        {(judges) => {
          const labelled = Object.entries(judges).filter(([, report]) => report.criteria.length);
          if (!labelled.length) return <Empty>No answer of this run has both a judge&apos;s verdict and yours. <Link to={`/evaluation/${id}`} className="underline">Open the run</Link></Empty>;
          return <div className="flex flex-col gap-4">{labelled.map(([name, report]) => <Section key={name} title={name}><AgreementTable criteria={report.criteria} /></Section>)}</div>;
        }}
      </Loaded>
    </Panel>
  );
}

