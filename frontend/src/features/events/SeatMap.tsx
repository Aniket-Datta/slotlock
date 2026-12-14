import { formatPrice } from "./format";
import type { Seat } from "./types";

type SeatVisualState =
  | "available"
  | "selected"
  | "pending"
  | "held"
  | "heldOther"
  | "booked"
  | "conflict";

const STATE_CLASSES: Record<SeatVisualState, string> = {
  available:
    "border-slate-600 bg-slate-800 text-slate-200 hover:border-indigo-400 hover:bg-indigo-500/20",
  selected: "border-indigo-400 bg-indigo-500 text-white",
  pending: "border-amber-400 bg-amber-500/30 text-amber-100 animate-pulse",
  held: "border-emerald-400 bg-emerald-600/30 text-emerald-100",
  heldOther: "border-slate-500 bg-slate-700 text-slate-300",
  booked: "border-slate-800 bg-slate-900 text-slate-600 line-through",
  conflict: "border-rose-400 bg-rose-600/30 text-rose-100",
};

const STATE_LABEL: Record<SeatVisualState, string> = {
  available: "available",
  selected: "selected",
  pending: "holding",
  held: "held by you",
  heldOther: "held by someone else",
  booked: "booked",
  conflict: "taken",
};

const LEGEND: { label: string; className: string }[] = [
  { label: "Available", className: STATE_CLASSES.available },
  { label: "Selected", className: STATE_CLASSES.selected },
  { label: "Holding", className: STATE_CLASSES.pending },
  { label: "Held by you", className: STATE_CLASSES.held },
  { label: "Held by others", className: STATE_CLASSES.heldOther },
  { label: "Booked", className: STATE_CLASSES.booked },
  { label: "Taken", className: STATE_CLASSES.conflict },
];

type SeatMapProps = {
  seats: Seat[];
  selected: string[];
  pending: string[];
  heldSeatIds: string[];
  conflict: string[];
  locked: boolean;
  onToggle: (seat: Seat) => void;
};

export function SeatMap({
  seats,
  selected,
  pending,
  heldSeatIds,
  conflict,
  locked,
  onToggle,
}: SeatMapProps) {
  const selectedSet = new Set(selected);
  const pendingSet = new Set(pending);
  const heldSet = new Set(heldSeatIds);
  const conflictSet = new Set(conflict);

  const sections = new Map<string, Map<string, Seat[]>>();
  for (const seat of seats) {
    const section = seat.section?.trim() ? seat.section : "General";
    const row = seat.row ?? "";
    const rows = sections.get(section) ?? new Map<string, Seat[]>();
    const rowSeats = rows.get(row) ?? [];
    rowSeats.push(seat);
    rows.set(row, rowSeats);
    sections.set(section, rows);
  }

  function stateOf(seat: Seat): SeatVisualState {
    if (heldSet.has(seat.id)) return "held";
    if (conflictSet.has(seat.id)) return "conflict";
    // Seats in the in-flight request are ours even if the server-side `held`
    // status arrives over the socket before the HTTP response.
    if (pendingSet.has(seat.id)) return "pending";
    // Authoritative server state wins over a stale local selection, so a seat
    // another user just held or booked cannot keep looking selectable.
    if (seat.status === "booked") return "booked";
    if (seat.status === "held") return "heldOther";
    if (selectedSet.has(seat.id)) return "selected";
    return "available";
  }

  if (seats.length === 0) {
    return (
      <div className="rounded-2xl border border-dashed border-slate-700 p-8 text-center text-sm text-slate-400">
        This event has no seats yet.
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap gap-2 text-xs text-slate-400">
        {LEGEND.map((item) => (
          <span key={item.label} className="inline-flex items-center gap-1.5">
            <span className={`h-3 w-3 rounded-sm border ${item.className}`} />
            {item.label}
          </span>
        ))}
      </div>

      <div className="space-y-6">
        {[...sections.entries()].map(([section, rows]) => (
          <section key={section} aria-label={`${section} section`}>
            <h3 className="mb-2 text-sm font-semibold text-slate-300">{section}</h3>
            <div className="space-y-2">
              {[...rows.entries()].map(([row, rowSeats]) => (
                <div key={row || "default"} className="flex items-start gap-2">
                  <span className="w-6 shrink-0 pt-2 text-right text-xs text-slate-500">
                    {row}
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {rowSeats.map((seat) => {
                      const state = stateOf(seat);
                      const selectable =
                        state === "available" || state === "selected";
                      return (
                        <button
                          key={seat.id}
                          type="button"
                          disabled={locked || !selectable}
                          aria-pressed={selectedSet.has(seat.id)}
                          title={`${seat.label} · ${formatPrice(seat.price_cents)} · ${STATE_LABEL[state]}`}
                          onClick={() => onToggle(seat)}
                          className={`h-9 min-w-9 rounded-md border px-2 text-xs font-medium transition disabled:cursor-not-allowed ${STATE_CLASSES[state]}`}
                        >
                          {seat.label}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}
