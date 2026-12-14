export const eventKeys = {
  all: ["events"] as const,
  list: (upcoming = true) => [...eventKeys.all, "list", { upcoming }] as const,
  detail: (eventId: string) => [...eventKeys.all, "detail", eventId] as const,
  seats: (eventId: string) => [...eventKeys.all, "seats", eventId] as const,
};
