import { useMutation, useQuery } from "@tanstack/react-query";
import { cn } from "cn";
import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { api, data, type Schemas } from "@/api/client";
import { useDocuments, usePipelines } from "@/api/hooks";
import { Choice, Empty, Loaded, Outcome, Page, Panel, Problem, Text } from "@/components/common";
import { RecordedQuestions } from "@/components/recorded";
import { Sources } from "@/components/sources";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { count, duration, label, when } from "@/lib/format";

export default function Inspector() {
  const { id } = useParams();
  const [search, setSearch] = useSearchParams();
  const tab = search.get("document") ? "chunks" : (search.get("tab") ?? "requests");
  return (
    <Page title="Pipeline inspector" about="Look inside: what a request did step by step, what each search setting finds, and how documents were split.">
      <Tabs value={tab} onValueChange={(value) => setSearch(value === "requests" ? {} : { tab: value })}>
        <TabsList>
          <TabsTrigger value="requests">One request, step by step</TabsTrigger>
          <TabsTrigger value="search">Compare searches</TabsTrigger>
          <TabsTrigger value="chunks">Passages of a document</TabsTrigger>
        </TabsList>
        <TabsContent value="requests" className="pt-3"><Requests id={id} /></TabsContent>
        <TabsContent value="search" className="pt-3"><Searches /></TabsContent>
        <TabsContent value="chunks" className="pt-3"><Chunks id={search.get("document") ?? ""} onChange={(document) => setSearch({ document })} /></TabsContent>
      </Tabs>
    </Page>
  );
}

function Requests({ id }: { id: string | undefined }) {
  const navigate = useNavigate();
  const traces = useQuery({ queryKey: ["traces"], queryFn: () => data(api.GET("/api/traces", { params: { query: { limit: 50 } } })) });
  const shown = id ?? traces.data?.[0]?.id;
  return (
    <div className="grid items-start gap-5 lg:grid-cols-[18rem_1fr]">
      <Panel title="Your latest questions">
        <Loaded query={traces} empty={<>Nothing asked yet. Start in the <Link to="/playground" className="underline">playground</Link>.</>}>
          {(all) => (
            <ul className="-mx-2 flex max-h-[36rem] flex-col gap-0.5 overflow-auto">
              {all.map((trace) => (
                <li key={trace.id}>
                  <button type="button" onClick={() => void navigate(`/inspector/${trace.id}`)}
                    className={cn("w-full rounded-md px-2 py-1.5 text-left hover:bg-accent", trace.id === shown && "bg-accent")}>
                    <span className="line-clamp-2 text-xs">{trace.question}</span>
                    <span className="text-[11px] text-muted-foreground">{trace.pipeline}, {trace.outcome ?? trace.status}, {duration(trace.duration_ms)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Loaded>
      </Panel>
      {shown ? <Trace id={shown} /> : <Empty>Choose a question.</Empty>}
    </div>
  );
}

function Trace({ id }: { id: string }) {
  const trace = useQuery({ queryKey: ["trace", id], queryFn: () => data(api.GET("/api/traces/{trace_id}", { params: { path: { trace_id: id } } })) });
  const [open, setOpen] = useState<number | null>(null);
  return (
    <Loaded query={trace}>
      {(record) => (
        <div className="flex min-w-0 flex-col gap-5">
          <Panel title={record.question} about={`${record.user_id}, ${when(record.created_at)}, pipeline ${record.pipeline}, configuration ${record.config_id}`}
            action={<Outcome passed={record.status === "ok" ? true : record.status === "error" ? false : null} words={[record.outcome ?? "finished", record.error_code?.replaceAll("_", " ") ?? "failed", "stopped"]} />}>
            {record.answer ? <Text>{record.answer}</Text> : <p className="text-xs text-muted-foreground">{record.error_message ?? "Stopped before there was an answer."}</p>}
          </Panel>
          <Panel title="Steps" about={`${duration(record.duration_ms)} in total. Bars show when each step ran. Choose one to see what it recorded.`}>
            <ol className="flex flex-col">
              {record.spans.map((span, position) => (
                <li key={position} className="border-b last:border-0">
                  <button type="button" aria-expanded={open === position} onClick={() => setOpen(open === position ? null : position)}
                    className="grid w-full grid-cols-[11rem_1fr_4.5rem] items-center gap-3 rounded px-1 py-1.5 text-left hover:bg-accent">
                    <span className={cn("truncate text-xs", span.parent != null && "pl-4 text-muted-foreground")}>{label(span.name)}</span>
                    <span className="relative h-2.5 rounded-sm bg-muted">
                      <span className="absolute inset-y-0 rounded-sm" style={{
                        left: `${Math.min(99, (span.start_ms / record.duration_ms) * 100)}%`,
                        width: `max(2px, ${Math.min(100, (span.duration_ms / record.duration_ms) * 100)}%)`,
                        background: span.status === "error" ? "var(--critical)" : "var(--chart-1)",
                      }} />
                    </span>
                    <span className="text-right text-xs tabular-nums text-muted-foreground">{duration(span.duration_ms)}</span>
                  </button>
                  {open === position && <Attributes span={span} />}
                </li>
              ))}
            </ol>
          </Panel>
        </div>
      )}
    </Loaded>
  );
}

function Attributes({ span }: { span: Schemas["SpanRecord"] }) {
  const entries = Object.entries(span.attributes);
  return (
    <div className="mb-2 rounded-md bg-muted/60 p-3 text-xs">
      {span.error && <p className="mb-2 text-critical-ink">{span.error}</p>}
      {!entries.length && !span.error && <p className="text-muted-foreground">This step recorded nothing but its duration.</p>}
      <dl className="grid grid-cols-[10rem_1fr] gap-x-3 gap-y-1">
        {entries.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-muted-foreground">{label(name)}</dt>
            <dd className="min-w-0 break-words tabular-nums">{Array.isArray(value) && typeof value[0] === "object" ? <Rows rows={value as Record<string, unknown>[]} /> : show(value)}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function Rows({ rows }: { rows: Record<string, unknown>[] }) {
  const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))].filter((name) => rows.some((row) => row[name] != null));
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[11px]">
        <thead><tr>{columns.map((name) => <th key={name} className="pr-3 text-left font-medium text-muted-foreground">{label(name)}</th>)}</tr></thead>
        <tbody>{rows.map((row, position) => <tr key={position}>{columns.map((name) => <td key={name} className="pr-3 whitespace-nowrap">{show(row[name])}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

const show = (value: unknown): string =>
  value == null ? "–"
  : typeof value === "number" ? (Number.isInteger(value) ? count(value) : value.toFixed(3))
  : Array.isArray(value) ? value.map(show).join(", ") || "none"
  : typeof value === "object" ? JSON.stringify(value)
  : String(value);

function Searches() {
  const pipelines = usePipelines();
  const [question, setQuestion] = useState("");
  const [left, setLeft] = useState("baseline");
  const [right, setRight] = useState("hybrid");
  const search = useMutation({
    mutationFn: async () => Promise.all([left, right].map(async (pipeline) => ({ pipeline, hits: await data(api.POST("/api/retrieve", { body: { question, pipeline } })) }))),
  });
  const names = pipelines.data?.map((pipeline) => pipeline.name) ?? [];
  return (
    <div className="flex flex-col gap-4">
      <form className="flex flex-wrap gap-2" onSubmit={(event) => { event.preventDefault(); search.mutate(); }}>
        <Input value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="Search text. No language model is used, so the result is immediate." aria-label="Question" className="min-w-64 flex-1" />
        <Choice label="Left" value={left} onChange={setLeft} options={names} />
        <Choice label="Right" value={right} onChange={setRight} options={names} />
        <Button type="submit" disabled={!question.trim() || search.isPending}>Search</Button>
      </form>
      <RecordedQuestions value={question} onChoose={setQuestion} />
      {search.isError && <Problem error={search.error} />}
      {search.data && (
        <div className="grid items-start gap-5 lg:grid-cols-2">
          {search.data.map(({ pipeline, hits }, side) => <Panel key={side} title={pipeline}><Sources list={pipeline} hits={hits} /></Panel>)}
        </div>
      )}
    </div>
  );
}

function Chunks({ id, onChange }: { id: string; onChange: (id: string) => void }) {
  const documents = useDocuments();
  const pipelines = usePipelines();
  const [pipeline, setPipeline] = useState("baseline");
  const chunks = useQuery({
    queryKey: ["chunks", id, pipeline],
    queryFn: () => data(api.GET("/api/documents/{document_id}/chunks", { params: { path: { document_id: id }, query: { pipeline } } })),
    enabled: Boolean(id),
  });
  const { chunking, embedding_model } = pipelines.data?.find((each) => each.name === pipeline)?.index ?? {};
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <Choice label="Document" value={id} onChange={onChange} options={documents.data?.map((document) => ({ value: document.id, label: document.title })) ?? []} />
        <Choice label="Pipeline" value={pipeline} onChange={setPipeline} options={pipelines.data?.map((each) => each.name) ?? []} />
        {chunking && <span className="text-xs text-muted-foreground">at most {count(chunking.max_chars ?? 0)} characters, {chunking.overlap_chars} shared with the previous passage, {embedding_model}</span>}
      </div>
      {!id ? <Empty>Choose a document.</Empty> : (
        <Loaded query={chunks} empty="This document has not been indexed for this pipeline.">
          {(all) => (
            <ol className="flex flex-col gap-2">
              {all.map((chunk, position) => {
                const shared = Math.max(0, (all[position - 1]?.end ?? 0) - chunk.start);
                return (
                  <li key={chunk.id} className="rounded-lg border p-3 text-xs">
                    <div className="mb-1.5 text-muted-foreground">Passage {chunk.ordinal + 1}{chunk.heading && `, ${chunk.heading}`}{chunk.page != null && `, page ${chunk.page}`}, characters {chunk.start}–{chunk.end}</div>
                    <p className="leading-relaxed whitespace-pre-wrap">
                      {shared > 0 && <mark className="rounded bg-chart-4/25 text-inherit" title="Also at the end of the previous passage">{chunk.text.slice(0, shared)}</mark>}
                      {chunk.text.slice(shared)}
                    </p>
                  </li>
                );
              })}
            </ol>
          )}
        </Loaded>
      )}
    </div>
  );
}
