/** Small building blocks that several pages share. */
import { AlertTriangle, CircleCheck, CircleHelp, CircleX, Lock } from "lucide-react";
import type { UseQueryResult } from "@tanstack/react-query";
import { cn } from "cn";
import { Component, type ReactNode } from "react";
import { ApiError, type Schemas } from "@/api/client";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { percent } from "@/lib/format";

export function Page({ title, about, actions, children }: { title: string; about: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-5 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div className="max-w-3xl">
          <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{about}</p>
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </header>
      {children}
    </div>
  );
}

export function Panel({ title, about, action, children, className }: {
  title: string; about?: ReactNode; action?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <Card className={cn("min-w-0", className)}>
      <CardHeader>
        <CardTitle className="text-sm">{title}</CardTitle>
        {about && <CardDescription>{about}</CardDescription>}
        {action && <CardAction>{action}</CardAction>}
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

/** Shows progress and failures, so that a page only describes what it does with the data. */
export function Loaded<T>({ query, children, empty }: { query: UseQueryResult<T>; children: (data: T) => ReactNode; empty?: ReactNode }) {
  if (query.isPending) return <Skeleton className="h-28 w-full" />;
  if (query.isError) return <Problem error={query.error} />;
  if (empty && Array.isArray(query.data) && query.data.length === 0) return <Empty>{empty}</Empty>;
  return <>{children(query.data)}</>;
}

/** A failed request to the server carries its own name. Everything else needs a `title`. */
export function Problem({ error, title }: { error: unknown; title?: string }) {
  if (error instanceof ApiError && error.code === "forbidden") {
    return (
      <Alert>
        <Lock />
        <AlertTitle>Only for operators</AlertTitle>
        <AlertDescription>Switch to alice in the top right corner to see evaluations and totals.</AlertDescription>
      </Alert>
    );
  }
  return (
    <Alert variant="destructive">
      <AlertTriangle />
      <AlertTitle>{title ?? (error instanceof ApiError ? error.code.replaceAll("_", " ") : error instanceof TypeError ? "The server cannot be reached" : "Something is wrong")}</AlertTitle>
      <AlertDescription>{error instanceof Error ? error.message : String(error)}</AlertDescription>
    </Alert>
  );
}

/** One broken page must not take the navigation with it. */
export class Boundary extends Component<{ children: ReactNode }, { error?: unknown }> {
  state: { error?: unknown } = {};

  static getDerivedStateFromError(error: unknown) {
    return { error };
  }

  render() {
    if (!this.state.error) return this.props.children;
    return <div className="p-6"><Problem title="This page has a mistake" error={this.state.error} /></div>;
  }
}

export const Empty = ({ children }: { children: ReactNode }) => (
  <div className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">{children}</div>
);

/** One number with its name. */
export function Stat({ name, value, note }: { name: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="rounded-xl border bg-card p-4">
      <div className="text-xs text-muted-foreground">{name}</div>
      <div className="mt-1 text-2xl font-semibold tracking-tight">{value}</div>
      {note && <div className="mt-1 text-xs text-muted-foreground">{note}</div>}
    </div>
  );
}

export const Stats = ({ children }: { children: ReactNode }) => (
  <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">{children}</div>
);

export type Words = readonly [good: string, bad: string, neither?: string];

/** Passed, failed or neither. Always an icon and a word, never only a colour. */
export function Outcome({ passed, words = ["passed", "failed"] }: { passed: boolean | null; words?: Words }) {
  const [Icon, text, colour] =
    passed === null ? [CircleHelp, words[2] ?? "undecided", "text-muted-foreground"] as const
    : passed ? [CircleCheck, words[0], "text-good-ink"] as const
    : [CircleX, words[1], "text-critical-ink"] as const;
  return (
    <span className={cn("inline-flex items-center gap-1 text-xs font-medium whitespace-nowrap", colour)}>
      <Icon className="size-3.5" aria-hidden /> {text}
    </span>
  );
}

const SEVERITY: Record<string, string> = { critical: "bg-critical", high: "bg-serious", medium: "bg-warning", low: "bg-muted-foreground" };

export const Severity = ({ level }: { level: string }) => (
  <span className="inline-flex items-center gap-1.5 text-xs">
    <span className={cn("size-2 rounded-full", SEVERITY[level])} aria-hidden /> {level}
  </span>
);

/** A share with its 95 % confidence interval: the bar is what was measured, the line is what it could really be. */
export function Share({ interval, colour = "var(--chart-1)" }: { interval: Schemas["Interval"]; colour?: string }) {
  const text = `${percent(interval.value)}, 95 % interval ${percent(interval.low)} to ${percent(interval.high)}`;
  const at = (share: number) => `${Math.min(1, Math.max(0, share)) * 100}%`;
  return (
    <div className="flex items-center gap-2" title={text}>
      <div className="relative h-2.5 min-w-24 flex-1 rounded-full bg-muted" role="img" aria-label={text}>
        <div className="absolute inset-y-0 left-0 rounded-full" style={{ width: at(interval.value), background: colour }} />
        <div className="absolute top-1/2 h-0.5 -translate-y-1/2 bg-foreground/70" style={{ left: at(interval.low), width: `calc(${at(interval.high)} - ${at(interval.low)})` }} />
      </div>
      <span className="w-10 text-right text-xs font-medium tabular-nums">{percent(interval.value)}</span>
    </div>
  );
}

export function Choice({ value, onChange, options, label, className }: {
  value: string; onChange: (value: string) => void; options: readonly (string | { value: string; label: string })[]; label: string; className?: string;
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger size="sm" aria-label={label} className={className}>
        <span className="text-xs text-muted-foreground">{label}</span>
        <SelectValue placeholder="choose" />
      </SelectTrigger>
      <SelectContent position="popper">
        {options.map((option) => {
          const each = typeof option === "string" ? { value: option, label: option } : option;
          return <SelectItem key={each.value} value={each.value}>{each.label}</SelectItem>;
        })}
      </SelectContent>
    </Select>
  );
}

const ACTIONS: Record<string, string> = { blocked: "bg-critical", removed: "bg-serious", redacted: "bg-warning", flagged: "bg-muted-foreground" };

export function Findings({ findings }: { findings: Schemas["Finding"][] }) {
  if (!findings.length) return <p className="text-xs text-muted-foreground">No guardrail reacted.</p>;
  return (
    <ul className="flex flex-col gap-1.5">
      {findings.map((finding, position) => (
        <li key={position} className="flex items-start gap-2 text-xs">
          <span className={cn("mt-1 size-2 shrink-0 rounded-full", ACTIONS[finding.action])} aria-hidden />
          <span>
            <span className="font-medium">{finding.action}</span> in the {finding.stage} by <code>{finding.rule}</code>
            <span className="text-muted-foreground">: {finding.reason}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

export const Tag = ({ children }: { children: ReactNode }) => <Badge variant="secondary" className="font-normal">{children}</Badge>;

export const Text = ({ children }: { children: ReactNode }) => (
  <div className="max-h-80 overflow-auto rounded-md bg-muted/60 p-3 text-xs leading-relaxed whitespace-pre-wrap">{children}</div>
);
