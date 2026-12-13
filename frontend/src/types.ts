export type UserRole = "CUSTOMER" | "AUDITOR" | "ADMIN";
export type SeatStatus = "AVAILABLE" | "HELD" | "BOOKED";
export type ShowDomain = "MOVIES" | "CONCERTS" | "SPORTS" | "COMEDY";

export interface AuthUser {
  id: number;
  username: string;
  display_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in_seconds: number;
  user: AuthUser;
}

export interface Seat {
  id: number;
  show_id: number;
  label: string;
  row_label: string;
  seat_number: number;
  tier: "VIP" | "PREMIUM" | "STANDARD" | string;
  price_paise: number;
  status: SeatStatus;
  held_by: string | null;
  held_until: string | null;
  booking_id: string | null;
}

export interface ShowSummary {
  id: number;
  slug: string;
  domain: ShowDomain;
  title: string;
  category: string;
  city: string;
  venue: string;
  format_tag: string;
  starts_at: string;
  description: string;
  waiting_room_enabled: boolean;
  waiting_room_capacity: number;
  external_source?: string | null;
  min_price_paise: number;
  available_count: number;
  held_count: number;
  booked_count: number;
  total_count: number;
}

/** Counts for the Welcome page and city picker; no showtimes. */
export interface ShowsOverview {
  experiences: number;
  venues: number;
  /** City -> category -> number of titles. */
  cities: Record<string, Partial<Record<ShowDomain, number>>>;
}

export interface SeatMapResponse {
  show: ShowSummary;
  seats: Seat[];
  cache_status: "HIT" | "MISS" | "BYPASSED";
  generated_at: string;
}

export interface BookingSeat {
  seat_id: number;
  label: string;
  tier: string;
  price_paise: number;
}

export interface Booking {
  id: string;
  show_id: number;
  user_id: string;
  status: "PENDING" | "CONFIRMED" | "EXPIRED" | "CANCELLED" | string;
  lock_strategy: string;
  total_paise: number;
  currency: string;
  held_until: string;
  payment_status: string;
  confirmed_at: string | null;
  deduction_percent?: number | null;
  deduction_paise?: number | null;
  refund_paise?: number | null;
  cancelled_at?: string | null;
  created_at: string;
  seats: BookingSeat[];
}

export interface CancellationPreview {
  booking_id: string;
  show_title: string;
  domain: string;
  booking_status: string;
  cancellable: boolean;
  reason: string;
  hours_before_show: number;
  paid_paise: number;
  deduction_percent: number;
  deduction_paise: number;
  refund_paise: number;
  terms_and_conditions: string[];
}

export interface PaymentAttempt {
  id: string;
  booking_id: string;
  idempotency_key: string;
  amount_paise: number;
  currency: string;
  status: string;
  gateway_reference: string;
  replayed: boolean;
  booking_status: string;
  payment_status: string;
}

export interface WebhookResult {
  event_id: string;
  status: "processed" | "duplicate_ignored" | "out_of_order_ignored" | "expired_ignored";
  booking_status: string;
  detail: string;
}

export interface AdversarialWebhookResponse {
  booking_id: string;
  mode: string;
  deliveries: WebhookResult[];
  final_booking_status: string;
}

export interface WaitingRoomStatus {
  show_id: number;
  user_id: string;
  waiting_room_enabled: boolean;
  admitted: boolean;
  position: number;
  queue_length: number;
  active_shoppers: number;
  capacity: number;
}

export interface AuditLog {
  id: number;
  show_id: number | null;
  booking_id: string | null;
  event_type: string;
  actor: string;
  actor_role: string;
  detail: string;
  created_at: string;
}

export interface HealthStatus {
  status: string;
  currency: string;
  database_dialect: string;
  redis_mode: string;
}

export interface CatalogSyncStatus {
  last_synced_at: string | null;
  source: string;
  added_shows: number;
  rolled_forward_shows: number;
  updated_metadata: number;
  live_items_discovered: number;
  live_sync_enabled: boolean;
  sync_interval_seconds: number;
}

export interface ListingSyncRun {
  id: number;
  provider: string;
  direction: "PULL" | "PUSH" | "WEBHOOK";
  status: "RUNNING" | "SUCCESS" | "FAILED";
  trigger: string;
  created: number;
  updated: number;
  removed: number;
  pushed: number;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface ListingsStatus {
  enabled: boolean;
  provider: ({ key: string; name: string } & Record<string, string>) | null;
  sync_interval_seconds?: number;
  push_enabled?: boolean;
  webhook_url?: string;
  active_shows?: number;
  removed_shows?: number;
  pushed_shows?: number;
  last_pull?: ListingSyncRun | null;
  last_push?: ListingSyncRun | null;
  last_webhook?: ListingSyncRun | null;
  recent_runs: ListingSyncRun[];
}
