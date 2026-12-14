import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import {
  createHold,
  fetchEvent,
  fetchHold,
  fetchSeatMap,
  releaseHold,
} from "../features/events/api";
import { formatDateTime } from "../features/events/format";
import { HoldPanel } from "../features/events/HoldPanel";
import { eventKeys } from "../features/events/queryKeys";
import { subscribeSeatEvents } from "../features/events/realtime";
import { SeatMap } from "../features/events/SeatMap";
import type { Seat, SeatMapData, SeatStatus } from "../features/events/types";
import { useSeatSelection } from "../features/events/useSeatSelection";
import { ApiError } from "../lib/api";
import { getToken } from "../lib/auth";

function takenSeatIds(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  const body = error.body;
  if (!body || typeof body !== "object" || !("detail" in body)) return [];
  const detail = (body as { detail: unknown }).detail;
  if (!detail || typeof detail !== "object" || !("taken_seat_ids" in detail)) return [];
  const ids = (detail as { taken_seat_ids: unknown }).taken_seat_ids;
  return Array.isArray(ids) ? ids.filter((id): id is string => typeof id === "string") : [];
}

function isSeatStatus(value: string): value is SeatStatus {
  return value === "available" || value === "held" || value === "booked";
}

export function EventDetailPage() {
  const { eventId: rawEventId } = useParams();
  const eventId = rawEventId ?? "";
  const queryClient = useQueryClient();

  const {
    selected,
    pending,
    hold,
    conflict,
    error,
    toggle,
    submit,
    markHeld,
    markConflict,
    seatTaken,
    markFailed,
    clear,
    clearError,
  } = useSeatSelection(eventId);

  const eventQuery = useQuery({
    queryKey: eventKeys.detail(eventId),
    queryFn: () => fetchEvent(eventId),
    enabled: Boolean(eventId),
  });

  const seatsQuery = useQuery({
    queryKey: eventKeys.seats(eventId),
    queryFn: () => fetchSeatMap(eventId),
    enabled: Boolean(eventId),
    staleTime: 0,
  });

  const holdMutation = useMutation({
    mutationFn: (seatIds: string[]) => createHold(eventId, seatIds),
    onSuccess: (created) => {
      markHeld({
        holdId: created.hold_id,
        seatIds: created.seat_ids,
        expiresAt: created.expires_at,
      });
      queryClient.setQueryData<SeatMapData>(eventKeys.seats(eventId), (current) =>
        current
          ? {
              ...current,
              seats: current.seats.map((seat) =>
                created.seat_ids.includes(seat.id)
                  ? { ...seat, status: "held" as const }
                  : seat,
              ),
            }
          : current,
      );
    },
    onError: (mutationError) => {
      const taken = takenSeatIds(mutationError);
      if (taken.length > 0) {
        markConflict(taken);
      } else {
        markFailed(
          mutationError instanceof Error ? mutationError.message : "Could not hold seats.",
        );
      }
      void queryClient.invalidateQueries({ queryKey: eventKeys.seats(eventId) });
    },
  });

  const releaseMutation = useMutation({
    mutationFn: (holdId: string) => releaseHold(holdId),
    onSuccess: () => {
      clear();
      void queryClient.invalidateQueries({ queryKey: eventKeys.seats(eventId) });
    },
    onError: (mutationError) => {
      if (
        mutationError instanceof ApiError &&
        (mutationError.status === 404 || mutationError.status === 410)
      ) {
        clear();
        void queryClient.invalidateQueries({ queryKey: eventKeys.seats(eventId) });
        return;
      }
      markFailed(
        mutationError instanceof Error
          ? mutationError.message
          : "Could not release the hold. Try again.",
      );
    },
  });

  // --- hold countdown + automatic expiry -----------------------------------
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!hold) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [hold]);

  const remainingSeconds = hold
    ? Math.max(0, Math.ceil((new Date(hold.expiresAt).getTime() - now) / 1000))
    : 0;

  const expiredHandled = useRef(false);
  useEffect(() => {
    if (!hold) {
      expiredHandled.current = false;
      return;
    }
    if (remainingSeconds > 0 || expiredHandled.current) return;
    expiredHandled.current = true;
    clear();
    void queryClient.invalidateQueries({ queryKey: eventKeys.seats(eventId) });
  }, [hold, remainingSeconds, clear, queryClient, eventId]);

  const validatedHoldId = useRef<string | null>(null);
  useEffect(() => {
    if (!hold) {
      validatedHoldId.current = null;
      return;
    }
    if (validatedHoldId.current === hold.holdId) return;
    validatedHoldId.current = hold.holdId;
    let cancelled = false;
    fetchHold(hold.holdId)
      .then((status) => {
        if (!cancelled && status.expired) clear();
      })
      .catch((validationError: unknown) => {
        if (cancelled) return;
        if (
          validationError instanceof ApiError &&
          (validationError.status === 404 || validationError.status === 410)
        ) {
          clear();
        }
      });
    return () => {
      cancelled = true;
    };
  }, [hold, clear]);

  // --- realtime seat updates ------------------------------------------------
  const connectedBefore = useRef(false);
  useEffect(() => {
    const token = getToken();
    if (!eventId || !token) return;
    connectedBefore.current = false;
    return subscribeSeatEvents({
      eventId,
      token,
      handlers: {
        onConnected: () => {
          // First connect is covered by the initial fetch; later connects mean
          // a gap, so resync the authoritative snapshot.
          if (connectedBefore.current) {
            void queryClient.invalidateQueries({ queryKey: eventKeys.seats(eventId) });
          }
          connectedBefore.current = true;
        },
        onDisconnected: () => undefined,
        onSeatChange: (change) => {
          if (!isSeatStatus(change.status)) return;
          const status = change.status;
          queryClient.setQueryData<SeatMapData>(eventKeys.seats(eventId), (current) =>
            current
              ? {
                  ...current,
                  seats: current.seats.map((seat) =>
                    seat.id === change.seat_id ? { ...seat, status } : seat,
                  ),
                }
              : current,
          );
          if (status === "held" || status === "booked") {
            seatTaken(change.seat_id);
          }
        },
      },
    });
  }, [eventId, queryClient, seatTaken]);

  const seats = seatsQuery.data?.seats ?? [];
  const availableCount = seats.filter((seat) => seat.status === "available").length;
  const busy = holdMutation.isPending || releaseMutation.isPending;

  function handleToggle(seat: Seat) {
    if (hold || seat.status !== "available") return;
    toggle(seat.id);
  }

  function handleHold() {
    if (hold || holdMutation.isPending || selected.length === 0) return;
    submit();
    holdMutation.mutate(selected);
  }

  function handleRelease() {
    if (!hold || releaseMutation.isPending) return;
    releaseMutation.mutate(hold.holdId);
  }

  return (
    <article className="space-y-6">
      <Link to="/" className="text-sm text-slate-400 hover:text-slate-200">
        ← All events
      </Link>

      {eventQuery.isLoading ? (
        <p className="text-sm text-slate-400">Loading event...</p>
      ) : null}

      {eventQuery.isError ? (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-200"
        >
          Could not load this event.
        </div>
      ) : null}

      {eventQuery.data ? (
        <header className="space-y-2">
          <h1 className="text-3xl font-bold tracking-tight">{eventQuery.data.title}</h1>
          <p className="text-sm text-slate-400">
            {eventQuery.data.venue ?? "Venue TBA"} ·{" "}
            {formatDateTime(eventQuery.data.starts_at)}
          </p>
          <p className="text-sm text-slate-500">
            {availableCount} of {seats.length} seats available
          </p>
          {eventQuery.data.description ? (
            <p className="max-w-2xl text-sm text-slate-400">
              {eventQuery.data.description}
            </p>
          ) : null}
        </header>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div>
          {seatsQuery.isLoading ? (
            <p className="text-sm text-slate-400">Loading seats...</p>
          ) : null}

          {seatsQuery.isError ? (
            <div
              role="alert"
              className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-sm text-rose-200"
            >
              Could not load the seat map.{" "}
              <button
                type="button"
                onClick={() => void seatsQuery.refetch()}
                className="underline"
              >
                Retry
              </button>
            </div>
          ) : null}

          {seatsQuery.data ? (
            <SeatMap
              seats={seats}
              selected={selected}
              pending={pending}
              heldSeatIds={hold?.seatIds ?? []}
              conflict={conflict}
              locked={Boolean(hold) || holdMutation.isPending}
              onToggle={handleToggle}
            />
          ) : null}
        </div>

        <aside className="h-max lg:sticky lg:top-6">
          <HoldPanel
            selectedCount={selected.length}
            hold={hold}
            remainingSeconds={remainingSeconds}
            busy={busy}
            disabled={seatsQuery.isLoading || seatsQuery.isError}
            error={error}
            onHold={handleHold}
            onRelease={handleRelease}
            onDismissError={clearError}
          />
        </aside>
      </div>
    </article>
  );
}
