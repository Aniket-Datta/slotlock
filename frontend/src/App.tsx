import { useQuery } from "@tanstack/react-query";

import { apiGet } from "./lib/api";

type Health = { status: string; db: boolean; redis: boolean };

export default function App() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => apiGet<Health>("/health"),
    retry: false,
  });

  const status = health.isLoading
    ? "checking…"
    : health.isError
      ? "offline (backend not running)"
      : health.data
        ? `ok — db:${String(health.data.db)} redis:${String(health.data.redis)}`
        : "unknown";

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-100">
      <section className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900 p-8 shadow-xl">
        <h1 className="text-3xl font-bold tracking-tight">SlotLock</h1>
        <p className="mt-2 text-sm text-slate-400">
          Concurrency-safe seat booking. Two people can never book the same seat.
        </p>
        <div className="mt-6 rounded-lg bg-slate-800 p-4 text-sm">
          <p className="font-medium">API status</p>
          <p className="mt-1 text-slate-400">{status}</p>
        </div>
      </section>
    </main>
  );
}
