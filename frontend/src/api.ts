import type {
  AdversarialWebhookResponse,
  AuditLog,
  AuthUser,
  Booking,
  CancellationPreview,
  CatalogSyncStatus,
  HealthStatus,
  ListingSyncRun,
  ListingsStatus,
  PaymentAttempt,
  SeatMapResponse,
  ShowSummary,
  ShowsOverview,
  TokenResponse,
  WaitingRoomStatus,
} from "./types";

const API_BASE = import.meta.env.VITE_API_BASE ?? "";
const TOKEN_STORAGE_KEY = "seatguard_jwt_token";

export function formatINR(paise: number): string {
  const rupees = paise / 100;
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: paise % 100 === 0 ? 0 : 2,
  }).format(rupees);
}

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const payload = await res.json();
      if (typeof payload?.detail === "string") {
        detail = payload.detail;
      }
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getHealth: () => request<HealthStatus>("/health"),

  login: (username: string, password: string) =>
    request<TokenResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),

  register: (username: string, display_name: string, password: string) =>
    request<TokenResponse>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({ username, display_name, password }),
    }),

  getMe: () => request<AuthUser>("/api/auth/me"),

  logout: () => request<{ status: string }>("/api/auth/logout", { method: "POST" }),

  getAuthOptions: () =>
    request<{ google: boolean; password_reset: boolean }>("/api/auth/options"),

  oauthStart: (provider: "google") =>
    request<{
      provider: "google";
      mode: "external" | "local_consent";
      state: string;
      authorize_url: string | null;
    }>(`/api/auth/oauth/${provider}/start`),

  oauthCallback: (
    provider: "google",
    params: { state: string; code?: string; email?: string; display_name?: string }
  ) =>
    request<TokenResponse>(`/api/auth/oauth/${provider}/callback`, {
      method: "POST",
      body: JSON.stringify(params),
    }),

  forgotPassword: (username: string) =>
    request<{ message: string; dev_reset_code: string | null }>("/api/auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({ username }),
    }),

  resetPassword: (username: string, reset_code: string, new_password: string) =>
    request<{ status: string }>("/api/auth/reset-password", {
      method: "POST",
      body: JSON.stringify({ username, reset_code, new_password }),
    }),

  listShows: (params?: { domain?: string; city?: string }) => {
    const qs = new URLSearchParams();
    if (params?.domain && params.domain !== "ALL") qs.set("domain", params.domain);
    if (params?.city && params.city !== "ALL") qs.set("city", params.city);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<ShowSummary[]>(`/api/shows${suffix}`);
  },

  listShowsByIds: (ids: number[]) =>
    request<ShowSummary[]>(`/api/shows?${ids.map((id) => `ids=${id}`).join("&")}`),

  getOverview: () => request<ShowsOverview>("/api/shows/overview"),

  getSeatMap: (showId: number, bypassCache = false) =>
    request<SeatMapResponse>(`/api/shows/${showId}/seats?bypass_cache=${bypassCache}`),

  getPosters: () =>
    request<Record<string, { vertical: string; horizontal?: string }>>("/api/shows/posters"),
  getSyncStatus: () => request<CatalogSyncStatus>("/api/shows/sync-status"),

  holdSeats: (params: {
    show_id: number;
    seat_ids: number[];
    lock_mode: "auto" | "optimistic" | "pessimistic";
  }) =>
    request<Booking>("/api/bookings/hold", {
      method: "POST",
      body: JSON.stringify(params),
    }),

  releaseBooking: (bookingId: string) =>
    request<Booking>(`/api/bookings/${bookingId}/release`, {
      method: "POST",
    }),

  getCancellationPreview: (bookingId: string) =>
    request<CancellationPreview>(`/api/bookings/${bookingId}/cancellation-preview`),

  cancelTicket: (bookingId: string, acceptedTerms: boolean) =>
    request<Booking>(`/api/bookings/${bookingId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ accepted_terms: acceptedTerms }),
    }),

  listBookings: (showId?: number) => {
    const qs = showId !== undefined ? `?show_id=${showId}` : "";
    return request<Booking[]>(`/api/bookings${qs}`);
  },

  payBooking: (params: {
    bookingId: string;
    idempotencyKey: string;
    outcome: "succeed" | "fail" | "pending_webhook";
  }) =>
    request<PaymentAttempt>(`/api/bookings/${params.bookingId}/pay`, {
      method: "POST",
      headers: {
        "Idempotency-Key": params.idempotencyKey,
      },
      body: JSON.stringify({ outcome: params.outcome }),
    }),

  joinWaitingRoom: (showId: number) =>
    request<WaitingRoomStatus>(`/api/shows/${showId}/waiting-room/join`, {
      method: "POST",
    }),

  // --- Separate Audit Center (AUDITOR / ADMIN) ---
  getAuditLogs: (params?: { showId?: number; eventType?: string; actor?: string }) => {
    const qs = new URLSearchParams({ limit: "100" });
    if (params?.showId !== undefined) qs.set("show_id", String(params.showId));
    if (params?.eventType) qs.set("event_type", params.eventType);
    if (params?.actor) qs.set("actor", params.actor);
    return request<AuditLog[]>(`/api/audit/logs?${qs.toString()}`);
  },

  // --- Admin Console (ADMIN only; listAllBookings also AUDITOR) ---
  resetShow: (showId: number) =>
    request<{ status: string; show_id: string }>(`/api/admin/shows/${showId}/reset`, {
      method: "POST",
    }),

  configureWaitingRoom: (showId: number, enabled: boolean, capacity: number) =>
    request<ShowSummary>(`/api/shows/${showId}/waiting-room/config`, {
      method: "POST",
      body: JSON.stringify({ enabled, capacity }),
    }),

  listAllBookings: (showId?: number) => {
    const qs = showId !== undefined ? `?show_id=${showId}&limit=50` : "?limit=50";
    return request<Booking[]>(`/api/admin/bookings${qs}`);
  },

  listUsers: () => request<AuthUser[]>("/api/admin/users"),

  publishShow: (params: {
    domain: "MOVIES" | "CONCERTS" | "SPORTS" | "COMEDY";
    title: string;
    category: string;
    city: string;
    venue: string;
    format_tag: string;
    starts_at?: string;
    starts_in_hours?: number;
    description: string;
    vip_price_paise: number;
    premium_price_paise: number;
    standard_price_paise: number;
    total_seats: number;
    waiting_room_enabled: boolean;
    waiting_room_capacity: number;
  }) =>
    request<ShowSummary>("/api/admin/shows", {
      method: "POST",
      body: JSON.stringify(params),
    }),

  getListingsStatus: () => request<ListingsStatus>("/api/admin/listings/status"),

  syncListingsNow: () =>
    request<{ pull: ListingSyncRun; push: ListingSyncRun | null }>("/api/admin/listings/sync", {
      method: "POST",
    }),

  refreshSchedule: () =>
    request<{
      added_shows: number;
      refreshed_shows: number;
      updated_shows: number;
      source: string;
    }>("/api/admin/shows/refresh-schedule", {
      method: "POST",
    }),

  triggerAdversarialWebhooks: (params: {
    booking_id: string;
    mode: "duplicate_success" | "out_of_order_fail_then_succeed" | "delayed_after_expiry";
    delay_ms?: number;
  }) =>
    request<AdversarialWebhookResponse>("/api/mock-gateway/adversarial", {
      method: "POST",
      body: JSON.stringify(params),
    }),
};
