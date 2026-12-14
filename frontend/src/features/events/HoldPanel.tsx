import { formatClock } from "./format";
import type { ActiveHold } from "./useSeatSelection";

type HoldPanelProps = {
  selectedCount: number;
  hold: ActiveHold | null;
  remainingSeconds: number;
  busy: boolean;
  disabled: boolean;
  error: string | null;
  onHold: () => void;
  onRelease: () => void;
  onDismissError: () => void;
};

export function HoldPanel({
  selectedCount,
  hold,
  remainingSeconds,
  busy,
  disabled,
  error,
  onHold,
  onRelease,
  onDismissError,
}: HoldPanelProps) {
  const seatWord = selectedCount === 1 ? "seat" : "seats";

  return (
    <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5">
      <h2 className="text-lg font-semibold">Your selection</h2>

      {hold ? (
        <div className="mt-3 space-y-3">
          <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3">
            <p className="text-sm font-medium text-emerald-200">Seats held</p>
            <p className="mt-1 font-mono text-2xl tabular-nums text-emerald-100">
              {formatClock(remainingSeconds)}
            </p>
            <p className="mt-1 text-xs text-emerald-200/70">
              Reserved automatically until the timer ends.
            </p>
          </div>
          <p className="text-sm text-slate-400">
            {hold.seatIds.length} {hold.seatIds.length === 1 ? "seat" : "seats"} reserved.
          </p>
          <button
            type="button"
            onClick={onRelease}
            disabled={busy}
            className="w-full rounded-md border border-slate-700 px-3 py-2 text-sm font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-60"
          >
            {busy ? "Releasing..." : "Release seats"}
          </button>
        </div>
      ) : (
        <div className="mt-3 space-y-3">
          <p className="text-sm text-slate-400">
            {selectedCount === 0
              ? "No seats selected."
              : `${selectedCount} ${seatWord} selected.`}
          </p>
          <button
            type="button"
            onClick={onHold}
            disabled={disabled || busy || selectedCount === 0}
            className="w-full rounded-md bg-indigo-500 px-3 py-2 text-sm font-semibold text-white hover:bg-indigo-400 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {busy ? "Holding..." : `Hold ${selectedCount} ${seatWord}`}
          </button>
          <p className="text-xs text-slate-500">
            Seats are held for 10 minutes, all-or-nothing.
          </p>
        </div>
      )}

      {error ? (
        <div
          role="alert"
          className="mt-4 flex items-start justify-between gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-200"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={onDismissError}
            aria-label="Dismiss error"
            className="shrink-0 text-rose-300 hover:text-rose-100"
          >
            ×
          </button>
        </div>
      ) : null}
    </section>
  );
}
