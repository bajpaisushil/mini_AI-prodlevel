import { useMutation, useQueryClient } from "@tanstack/react-query";
import { cn } from "cn";
import { CircleX, LoaderCircle, Moon, Square, Sun, X } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router";
import { api, currentUser, data } from "@/api/client";
import { useHealth, useJob, useRefreshAfterRuns, useUsers } from "@/api/hooks";
import { Boundary, Choice } from "@/components/common";
import { DemoNotice, isDemo } from "@/components/recorded";
import { Button } from "@/components/ui/button";
import { PAGES } from "@/pages";

const GROUPS = ["Use", "Measure", "Protect", "Operate"] as const;

export function Layout({ children }: { children: ReactNode }) {
  const client = useQueryClient();
  const { pathname } = useLocation();
  const [user, setUser] = useState(currentUser.get);
  const actAs = (id: string) => {
    currentUser.set(id);
    setUser(id);
    void client.resetQueries({ predicate: ({ queryKey }) => queryKey[0] !== "users" });
  };
  return (
    <div className="flex min-h-screen">
      <nav className="sticky top-0 hidden h-screen w-56 shrink-0 flex-col gap-4 overflow-y-auto border-r bg-sidebar p-3 md:flex" aria-label="Pages">
        <Link to="/" className="flex items-center gap-2 px-2 pt-1">
          <img src="/icon.svg" alt="" className="size-7" />
          <span className="text-sm leading-tight font-semibold">LocalAI<br />Reliability Lab</span>
        </Link>
        {GROUPS.map((group) => (
          <div key={group}>
            <div className="px-2 pb-1 text-[11px] font-medium text-muted-foreground">{group}</div>
            {PAGES.filter((page) => page.group === group).map(({ path, name, icon: Icon }) => (
              <NavLink key={path} to={path} end={path === "/"}
                className={({ isActive }) => cn("flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-muted-foreground hover:bg-accent hover:text-foreground", isActive && "bg-accent font-medium text-foreground")}>
                <Icon className="size-4" aria-hidden /> {name}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar onUser={actAs} />
        {/* The user is part of the key: nothing that the previous one was shown may stay on the screen. */}
        <main key={user} className="flex-1"><Boundary key={pathname.split("/")[1]}>{children}</Boundary></main>
      </div>
    </div>
  );
}

function TopBar({ onUser }: { onUser: (id: string) => void }) {
  const health = useHealth();
  const missing = health.data?.models.filter((model) => !model.ready) ?? [];
  const [text, colour] = health.isError
    ? ["The server cannot be reached", "bg-critical"]
    : missing.length
      ? [`${missing.map((model) => model.name).join(" and ")} not available`, "bg-warning"]
      : health.data
        ? ["Models ready", "bg-good"]
        : ["Checking", "bg-muted-foreground"];
  return (
    <div className="sticky top-0 z-10 flex min-h-12 flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b bg-background/95 px-4 py-1.5 backdrop-blur">
      <PageSwitch />
      {isDemo ? <DemoNotice /> : (
        <span className="flex items-center gap-2 text-xs text-muted-foreground" title={missing.map((model) => model.problem).join("\n")}>
          <span className={cn("size-2 rounded-full", colour)} aria-hidden /> {text}
        </span>
      )}
      <div className="flex items-center gap-2">
        <RunningJob />
        <UserSwitch onChange={onUser} />
        <ThemeSwitch />
      </div>
    </div>
  );
}

/** Takes the place of the side bar in a narrow window. */
function PageSwitch() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const current = PAGES.find((page) => page.path === `/${pathname.split("/")[1]}`);
  return (
    <Choice className="md:hidden" label="Page" value={current?.path ?? "/"} onChange={(path) => void navigate(path)}
      options={PAGES.map((page) => ({ value: page.path, label: page.name }))} />
  );
}

/** The run that is active, or why the last one failed. A run can fail before it has written a single result. */
function RunningJob() {
  const job = useJob();
  const client = useQueryClient();
  const [dismissed, setDismissed] = useState("");
  const stop = useMutation({ mutationFn: () => data(api.DELETE("/api/job")), onSettled: () => client.invalidateQueries() });
  useRefreshAfterRuns();
  if (!job.data) return null;
  const { running, own, title, log, failed } = job.data;
  const last = log.trimEnd().split("\n").at(-1)?.trim() ?? "";
  if (running) {
    return (
      <span className="flex items-center gap-2 rounded-md border px-2 py-1 text-xs">
        <LoaderCircle className="size-3.5 animate-spin" aria-hidden />
        <span className="font-medium">{own ? title : "a run from the command line"}</span>
        <span className="hidden max-w-56 truncate text-muted-foreground lg:inline">{last}</span>
        {own && <Button size="icon-xs" variant="ghost" aria-label="Stop this run" disabled={stop.isPending} onClick={() => stop.mutate()}><Square /></Button>}
      </span>
    );
  }
  if (!failed || dismissed === log) return null;
  return (
    <span role="alert" className="flex items-center gap-2 rounded-md border border-critical px-2 py-1 text-xs" title={log}>
      <CircleX className="size-3.5 text-critical-ink" aria-hidden />
      <span className="max-w-96"><span className="font-medium">{title} failed.</span> {last}</span>
      <Button size="icon-xs" variant="ghost" aria-label="Hide this message" onClick={() => setDismissed(log)}><X /></Button>
    </span>
  );
}

function UserSwitch({ onChange }: { onChange: (id: string) => void }) {
  const users = useUsers();
  if (!users.data) return null;
  const chosen = users.data.find((user) => user.id === currentUser.get()) ?? users.data.find((user) => user.is_default);
  return (
    <Choice label="Acting as" value={chosen?.id ?? ""}
      options={users.data.map((user) => ({ value: user.id, label: `${user.id} (${user.tenant}${user.operator ? ", operator" : ""})` }))}
      onChange={onChange} />
  );
}

function ThemeSwitch() {
  const [dark, setDark] = useState(() => (localStorage.getItem("theme") ?? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark");
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);
  return (
    <Button size="icon-sm" variant="ghost" aria-label={dark ? "Use light colours" : "Use dark colours"}
      onClick={() => { localStorage.setItem("theme", dark ? "light" : "dark"); setDark(!dark); }}>
      {dark ? <Sun /> : <Moon />}
    </Button>
  );
}
