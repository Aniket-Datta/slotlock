import { useCallback, useEffect, useReducer, useRef } from "react";

/**
 * Server-enforced seat limit (``HoldCreate.seat_ids`` max_length). The client
 * stops selection at the same bound so the user never hits a surprise 422.
 */
export const MAX_SEATS_PER_HOLD = 100;

const HOLD_STORAGE_PREFIX = "slotlock:hold:";

export type ActiveHold = {
  eventId: string;
  holdId: string;
  seatIds: string[];
  expiresAt: string;
};

type SelectionState = {
  selected: string[];
  pending: string[];
  hold: ActiveHold | null;
  conflict: string[];
  error: string | null;
};

type SelectionAction =
  | { type: "toggle"; seatId: string }
  | { type: "submit" }
  | { type: "held"; hold: ActiveHold }
  | { type: "conflict"; seatIds: string[] }
  | { type: "seatTaken"; seatId: string }
  | { type: "failed"; message: string }
  | { type: "restore"; hold: ActiveHold | null }
  | { type: "clear" }
  | { type: "clearError" };

const initialState: SelectionState = {
  selected: [],
  pending: [],
  hold: null,
  conflict: [],
  error: null,
};

function reducer(state: SelectionState, action: SelectionAction): SelectionState {
  switch (action.type) {
    case "toggle": {
      if (state.hold) return state;
      if (state.selected.includes(action.seatId)) {
        return {
          ...state,
          selected: state.selected.filter((id) => id !== action.seatId),
          conflict: state.conflict.filter((id) => id !== action.seatId),
          error: null,
        };
      }
      if (state.selected.length >= MAX_SEATS_PER_HOLD) {
        return {
          ...state,
          error: `You can hold up to ${MAX_SEATS_PER_HOLD} seats at once.`,
        };
      }
      return {
        ...state,
        selected: [...state.selected, action.seatId],
        conflict: state.conflict.filter((id) => id !== action.seatId),
        error: null,
      };
    }
    case "submit": {
      if (state.selected.length === 0 || state.hold) return state;
      return { ...state, pending: state.selected, conflict: [], error: null };
    }
    case "held":
      return {
        ...state,
        hold: action.hold,
        selected: [],
        pending: [],
        conflict: [],
        error: null,
      };
    case "conflict": {
      const taken = new Set(action.seatIds);
      return {
        ...state,
        selected: state.selected.filter((id) => !taken.has(id)),
        pending: [],
        conflict: action.seatIds,
        error:
          action.seatIds.length > 0
            ? "Some seats were taken while you were choosing. Pick another."
            : "Those seats are no longer available.",
      };
    }
    case "seatTaken": {
      // A seat vanished from under the user while they were choosing. Never
      // touch seats in the in-flight hold request: the server publishes its own
      // `seat.held` before the 201 response returns, and those seats are ours.
      if (state.hold || state.pending.includes(action.seatId)) return state;
      if (!state.selected.includes(action.seatId)) return state;
      return {
        ...state,
        selected: state.selected.filter((id) => id !== action.seatId),
        conflict: state.conflict.includes(action.seatId)
          ? state.conflict
          : [...state.conflict, action.seatId],
        error: "Some seats were taken while you were choosing. Pick another.",
      };
    }
    case "failed":
      return { ...state, pending: [], error: action.message };
    case "restore":
      return action.hold ? { ...initialState, hold: action.hold } : initialState;
    case "clear":
      return initialState;
    case "clearError":
      return { ...state, error: null, conflict: [] };
  }
}

function storage(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isActiveHold(value: unknown): value is ActiveHold {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.eventId === "string" &&
    typeof candidate.holdId === "string" &&
    isStringArray(candidate.seatIds) &&
    typeof candidate.expiresAt === "string" &&
    Number.isFinite(Date.parse(candidate.expiresAt))
  );
}

function readStoredHold(eventId: string): ActiveHold | null {
  if (!eventId) return null;
  const store = storage();
  if (!store) return null;
  try {
    const raw = store.getItem(HOLD_STORAGE_PREFIX + eventId);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!isActiveHold(parsed) || parsed.eventId !== eventId) return null;
    if (Date.parse(parsed.expiresAt) <= Date.now()) return null;
    return parsed;
  } catch {
    return null;
  }
}

function writeStoredHold(hold: ActiveHold): void {
  const store = storage();
  if (!store) return;
  try {
    store.setItem(HOLD_STORAGE_PREFIX + hold.eventId, JSON.stringify(hold));
  } catch {
    // Storage can be unavailable (private mode/quota); the hold still works in memory.
  }
}

function clearStoredHold(eventId: string): void {
  const store = storage();
  if (!store) return;
  try {
    store.removeItem(HOLD_STORAGE_PREFIX + eventId);
  } catch {
    // Nothing to do if storage is unavailable.
  }
}

function createInitialState(eventId: string): SelectionState {
  const hold = readStoredHold(eventId);
  return hold ? { ...initialState, hold } : initialState;
}

export function useSeatSelection(eventId: string) {
  const [state, dispatch] = useReducer(reducer, eventId, createInitialState);

  const previousEventId = useRef(eventId);
  useEffect(() => {
    if (previousEventId.current === eventId) return;
    previousEventId.current = eventId;
    dispatch({ type: "restore", hold: readStoredHold(eventId) });
  }, [eventId]);

  // Persist only the server-issued hold: selections stay tab-local, but a
  // reload must not orphan a hold the server still considers active.
  useEffect(() => {
    if (!eventId) return;
    if (state.hold && state.hold.eventId === eventId) {
      writeStoredHold(state.hold);
      return;
    }
    if (!state.hold) clearStoredHold(eventId);
  }, [eventId, state.hold]);

  const toggle = useCallback((seatId: string) => dispatch({ type: "toggle", seatId }), []);
  const submit = useCallback(() => dispatch({ type: "submit" }), []);
  const markHeld = useCallback(
    (hold: Omit<ActiveHold, "eventId">) =>
      dispatch({ type: "held", hold: { ...hold, eventId } }),
    [eventId],
  );
  const markConflict = useCallback(
    (seatIds: string[]) => dispatch({ type: "conflict", seatIds }),
    [],
  );
  const seatTaken = useCallback(
    (seatId: string) => dispatch({ type: "seatTaken", seatId }),
    [],
  );
  const markFailed = useCallback(
    (message: string) => dispatch({ type: "failed", message }),
    [],
  );
  const clear = useCallback(() => dispatch({ type: "clear" }), []);
  const clearError = useCallback(() => dispatch({ type: "clearError" }), []);

  return {
    ...state,
    toggle,
    submit,
    markHeld,
    markConflict,
    seatTaken,
    markFailed,
    clear,
    clearError,
  };
}

export type SeatSelection = ReturnType<typeof useSeatSelection>;
