import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { fetchEvents } from "../features/events/api";
import { formatDateTime } from "../features/events/format";
import { eventKeys } from "../features/events/queryKeys";

export function HomePage() {
  const eventsQuery = useQuery({
    queryKey: eventKeys.list(true),
    queryFn: () => fetchEvents(true),
  });

  return (
    <section className="space-y-6">
      <header>
        <h1 className="text-3xl font-bold tracking-tight">Upcoming events</h1>
        <p className="mt-1 text-sm text-slate-400">
          Pick an event, choose your seats, and hold them while you check out.
        </p>
      </header>

      {eventsQuery.isLoading ? (
        <p className="text-sm text-slate-400">Loading events...</p>
      ) : null}

      {eventsQuery.isError ? (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-200"
        >
          Could not load events.{" "}
          <button
            type="button"
            onClick={() => void eventsQuery.refetch()}
            className="underline"
          >
            Retry
          </button>
        </div>
      ) : null}

      {eventsQuery.data && eventsQuery.data.items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-700 p-8 text-center text-sm text-slate-400">
          No upcoming events yet.
        </div>
      ) : null}

      <ul className="grid gap-4 sm:grid-cols-2">
        {eventsQuery.data?.items.map((event) => (
          <li key={event.id}>
            <Link
              to={`/events/${event.id}`}
              className="block h-full rounded-2xl border border-slate-800 bg-slate-900 p-5 transition hover:border-indigo-500/60 hover:bg-slate-900/80"
            >
              <h2 className="text-lg font-semibold text-white">{event.title}</h2>
              <p className="mt-1 text-sm text-slate-400">{event.venue ?? "Venue TBA"}</p>
              <p className="mt-1 text-sm text-slate-500">
                {formatDateTime(event.starts_at)}
              </p>
              <span className="mt-4 inline-block text-sm font-medium text-indigo-300">
                View seats →
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
