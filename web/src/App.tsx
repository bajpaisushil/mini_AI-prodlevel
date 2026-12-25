import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense } from "react";
import { BrowserRouter, Route, Routes } from "react-router";
import { ApiError } from "@/api/client";
import { Layout } from "@/components/layout";
import { Skeleton } from "@/components/ui/skeleton";
import { TooltipProvider } from "@/components/ui/tooltip";
import { PAGES } from "@/pages";

const client = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      // A refusal or a mistake in the request stays one, however often it is repeated.
      retry: (failures, error) => !(error instanceof ApiError) && failures < 2,
    },
  },
});

const pages = PAGES.map((page) => ({ ...page, Component: lazy(page.load) }));

export function App() {
  return (
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <BrowserRouter>
          <Layout>
            <Suspense fallback={<Skeleton className="m-6 h-40" />}>
              <Routes>
                {pages.map(({ path, routes, Component }) =>
                  [path, ...(routes ?? [])].map((each) => <Route key={each} path={each} element={<Component />} />),
                )}
                <Route path="*" element={<p className="p-6 text-sm">This page does not exist.</p>} />
              </Routes>
            </Suspense>
          </Layout>
        </BrowserRouter>
      </TooltipProvider>
    </QueryClientProvider>
  );
}
