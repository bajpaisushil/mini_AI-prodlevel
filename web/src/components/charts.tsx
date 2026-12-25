/** Charts. One axis each, thin marks, text in text colours, and exact values on hover. */
import type { ReactNode } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export type Series = { key: string; name: string; colour: string };
type Row = Record<string, string | number | null>;

const TICK = { fill: "var(--muted-foreground)", fontSize: 11 };

function Hint({ active, payload, label, format }: {
  active?: boolean; payload?: { name: string; value: number; color?: string; payload: Row }[]; label?: ReactNode; format: (value: number) => string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-lg border bg-popover px-3 py-2 text-xs shadow-md">
      <div className="mb-1 font-medium">{label}</div>
      {payload.map((entry) => (
        <div key={entry.name} className="flex items-center gap-2">
          <span className="size-2 rounded-full" style={{ background: entry.color }} />
          <span className="text-muted-foreground">{entry.name}</span>
          <span className="ml-auto pl-4 tabular-nums">{format(entry.value)}</span>
        </div>
      ))}
    </div>
  );
}

export const Legend = ({ series }: { series: Series[] }) => (
  <div className="mb-2 flex flex-wrap gap-4 text-xs text-muted-foreground">
    {series.map((each) => (
      <span key={each.key} className="inline-flex items-center gap-1.5">
        <span className="size-2.5 rounded-sm" style={{ background: each.colour }} /> {each.name}
      </span>
    ))}
  </div>
);

export function Lines({ rows, x, series, format, domain, height = 220 }: {
  rows: Row[]; x: string; series: Series[]; format: (value: number) => string; domain?: [number, number]; height?: number;
}) {
  return (
    <div>
      {series.length > 1 && <Legend series={series} />}
      <ResponsiveContainer width="100%" height={height}>
        <LineChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey={x} tick={TICK} tickLine={false} axisLine={{ stroke: "var(--grid)" }} minTickGap={24} />
          <YAxis tick={TICK} tickLine={false} axisLine={false} width={48} tickFormatter={format} domain={domain ?? [0, "auto"]} />
          <Tooltip content={(props) => <Hint {...(props as object)} format={format} />} cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1 }} />
          {series.map((each) => (
            <Line key={each.key} dataKey={each.key} name={each.name} stroke={each.colour} strokeWidth={2} connectNulls isAnimationActive={false}
              dot={rows.length <= 24 ? { r: 4, fill: each.colour, stroke: "var(--card)", strokeWidth: 2 } : false} activeDot={{ r: 5 }} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function Columns({ rows, x, series, format, height = 200 }: {
  rows: Row[]; x: string; series: Series[]; format: (value: number) => string; height?: number;
}) {
  return (
    <div>
      {series.length > 1 && <Legend series={series} />}
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: 0 }} barGap={2}>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis dataKey={x} tick={TICK} tickLine={false} axisLine={{ stroke: "var(--grid)" }} minTickGap={12} />
          <YAxis tick={TICK} tickLine={false} axisLine={false} width={48} tickFormatter={format} allowDecimals={false} />
          <Tooltip content={(props) => <Hint {...(props as object)} format={format} />} cursor={{ fill: "var(--muted)", opacity: 0.5 }} />
          {series.map((each) => (
            <Bar key={each.key} dataKey={each.key} name={each.name} fill={each.colour} maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

/** Horizontal bars with the name in front and the value at the end, for names that are too long for an axis. */
export function Ranked({ rows, format, series }: { rows: { name: string; values: (number | null)[] }[]; series: Series[]; format: (value: number) => string }) {
  const largest = Math.max(...rows.flatMap((row) => row.values.map((value) => value ?? 0)), 1e-9);
  return (
    <div>
      {series.length > 1 && <Legend series={series} />}
      <div className="grid grid-cols-[minmax(7rem,auto)_1fr] items-center gap-x-3 gap-y-2.5">
        {rows.map((row) => (
          <div key={row.name} className="contents">
            <span className="text-xs">{row.name}</span>
            <div className="flex flex-col gap-0.5">
              {row.values.map((value, position) => (
                <div key={series[position]?.key} className="flex items-center gap-2" title={`${row.name}, ${series[position]?.name}: ${value == null ? "not measured" : format(value)}`}>
                  <div className="h-3 min-w-px rounded-r-[4px]" style={{ width: `${((value ?? 0) / largest) * 80}%`, background: series[position]?.colour }} />
                  <span className="text-[11px] tabular-nums text-muted-foreground">{value == null ? "–" : format(value)}</span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
