export type SeatStatus = "available" | "held" | "booked";

export type EventSummary = {
  id: string;
  title: string;
  venue: string | null;
  starts_at: string;
  created_at: string;
};

export type EventList = {
  items: EventSummary[];
  total: number;
  limit: number;
  offset: number;
};

export type EventDetail = {
  id: string;
  organizer_id: string;
  title: string;
  description: string | null;
  venue: string | null;
  starts_at: string;
  created_at: string;
  seat_count: number;
  available_count: number;
};

export type Seat = {
  id: string;
  section: string | null;
  row: string | null;
  label: string;
  price_cents: number;
  status: SeatStatus;
};

export type SeatMapData = {
  event_id: string;
  as_of: string;
  seats: Seat[];
};

export type Hold = {
  hold_id: string;
  event_id: string;
  seat_ids: string[];
  expires_at: string;
};

export type HoldStatus = Hold & {
  expired: boolean;
  seconds_remaining: number;
};

export type ReleaseResult = {
  hold_id: string;
  released_seat_ids: string[];
};

export type SeatChangeMessage = {
  type: "seat.held" | "seat.released" | "seat.booked";
  event_id: string;
  seat_id: string;
  status: string;
  hold_id?: string | null;
};
