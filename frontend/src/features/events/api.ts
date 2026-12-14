import { apiGet, apiPost } from "../../lib/api";
import type { EventDetail, EventList, Hold, HoldStatus, ReleaseResult, SeatMapData } from "./types";

export function fetchEvents(upcoming = true): Promise<EventList> {
  return apiGet<EventList>(`/events?upcoming=${String(upcoming)}`);
}

export function fetchEvent(eventId: string): Promise<EventDetail> {
  return apiGet<EventDetail>(`/events/${eventId}`);
}

export function fetchSeatMap(eventId: string): Promise<SeatMapData> {
  return apiGet<SeatMapData>(`/events/${eventId}/seats`);
}

export function createHold(eventId: string, seatIds: string[]): Promise<Hold> {
  return apiPost<Hold>("/holds", { event_id: eventId, seat_ids: seatIds });
}

export function releaseHold(holdId: string): Promise<ReleaseResult> {
  return apiPost<ReleaseResult>(`/holds/${holdId}/release`);
}

export function fetchHold(holdId: string): Promise<HoldStatus> {
  return apiGet<HoldStatus>(`/holds/${holdId}`);
}
