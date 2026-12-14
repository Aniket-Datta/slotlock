import { z } from "zod";

import { API_URL } from "../../lib/api";
import type { SeatChangeMessage } from "./types";

const connectedSchema = z.object({
  type: z.literal("connected"),
  event_id: z.string(),
});

const pingSchema = z.object({
  type: z.literal("ping"),
});

const seatChangeSchema = z.object({
  type: z.enum(["seat.held", "seat.released", "seat.booked"]),
  event_id: z.string(),
  seat_id: z.string(),
  status: z.string(),
  hold_id: z.string().nullable().optional(),
});

const messageSchema = z.union([connectedSchema, pingSchema, seatChangeSchema]);

export type RealtimeHandlers = {
  /** Fired on every successful (re)connect, including the first one. */
  onConnected: () => void;
  onDisconnected: () => void;
  onSeatChange: (change: SeatChangeMessage) => void;
};

type Subscription = {
  eventId: string;
  token: string;
  handlers: RealtimeHandlers;
};

const HEARTBEAT_TIMEOUT_MS = 45_000;
const MAX_RECONNECT_DELAY_MS = 30_000;

let socket: WebSocket | null = null;
let subscription: Subscription | null = null;
let reconnectTimer: number | null = null;
let heartbeatTimer: number | null = null;
let reconnectAttempt = 0;
let stopped = false;

function socketUrl(eventId: string, token: string): string {
  const base = API_URL.replace(/^http/, "ws");
  return `${base}/ws/events/${encodeURIComponent(eventId)}?token=${encodeURIComponent(token)}`;
}

function clearTimers(): void {
  if (reconnectTimer !== null) {
    window.clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (heartbeatTimer !== null) {
    window.clearTimeout(heartbeatTimer);
    heartbeatTimer = null;
  }
}

function disposeSocket(): void {
  const current = socket;
  socket = null;
  if (!current) return;
  current.onopen = null;
  current.onmessage = null;
  current.onclose = null;
  current.onerror = null;
  if (
    current.readyState === WebSocket.OPEN ||
    current.readyState === WebSocket.CONNECTING
  ) {
    current.close();
  }
}

function scheduleReconnect(): void {
  if (stopped || !subscription || reconnectTimer !== null) return;
  const ceiling = Math.min(1000 * 2 ** reconnectAttempt, MAX_RECONNECT_DELAY_MS);
  reconnectAttempt += 1;
  // Full jitter: spread reconnects instead of thundering-herd retries.
  const delay = ceiling / 2 + Math.random() * (ceiling / 2);
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, delay);
}

function armHeartbeat(): void {
  if (heartbeatTimer !== null) window.clearTimeout(heartbeatTimer);
  heartbeatTimer = window.setTimeout(() => {
    heartbeatTimer = null;
    // Server pings every 30s; silence means the socket is half-open.
    socket?.close();
  }, HEARTBEAT_TIMEOUT_MS);
}

function connect(): void {
  if (stopped || !subscription) return;
  disposeSocket();
  const { eventId, token, handlers } = subscription;
  const ws = new WebSocket(socketUrl(eventId, token));
  socket = ws;

  ws.onopen = () => {
    reconnectAttempt = 0;
    armHeartbeat();
  };

  ws.onmessage = (event) => {
    armHeartbeat();
    let message: z.infer<typeof messageSchema>;
    try {
      message = messageSchema.parse(JSON.parse(event.data as string));
    } catch {
      return;
    }
    if (message.type === "ping") return;
    if (message.type === "connected") {
      handlers.onConnected();
      return;
    }
    handlers.onSeatChange(message);
  };

  ws.onerror = () => {
    ws.close();
  };

  ws.onclose = () => {
    if (heartbeatTimer !== null) {
      window.clearTimeout(heartbeatTimer);
      heartbeatTimer = null;
    }
    if (stopped || !subscription) return;
    handlers.onDisconnected();
    scheduleReconnect();
  };
}

/**
 * Keeps a single module-level socket for the seat map. Calling this again with
 * a different event tears the old connection down first, so the app never
 * accumulates sockets as the user navigates.
 */
export function subscribeSeatEvents(next: Subscription): () => void {
  stopped = false;
  subscription = next;
  reconnectAttempt = 0;
  clearTimers();
  connect();

  return () => {
    if (subscription !== next) return;
    stopped = true;
    subscription = null;
    clearTimers();
    disposeSocket();
  };
}
