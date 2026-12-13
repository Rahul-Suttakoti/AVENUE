import { useCallback, useEffect, useState } from "react";
import { ClipboardList, Lock, RefreshCw } from "lucide-react";
import { api } from "../api";
import type { AuditLog, AuthUser, ShowSummary } from "../types";

interface AuditCenterProps {
  user: AuthUser | null;
  shows: ShowSummary[];
  activityTick: number; // goes up when something happened on the server
  onOpenAuth: () => void;
}

const EVENT_LABELS: Record<string, string> = {
  SEAT_HELD: "Seats Reserved",
  BOOKING_CONFIRMED: "Booking Confirmed",
  BOOKING_CANCELLED: "Reservation Cancelled",
  HOLD_EXPIRED: "Reservation Expired",
  HOLD_EXPIRED_INLINE: "Expired Seats Released",
  PAYMENT_FAILED: "Payment Failed",
  PAYMENT_INITIATED: "Payment Started",
  WEBHOOK_OUT_OF_ORDER: "Late Payment Update Ignored",
  WEBHOOK_EXPIRED_IGNORED: "Expired Payment Ignored",
  AUTH_LOGIN: "User Signed In",
  AUTH_OAUTH_LOGIN: "Social Sign-In",
  AUTH_LOGOUT: "User Signed Out",
  AUTH_LOGIN_FAILED: "Failed Sign-In",
  AUTH_REGISTER: "New Account Created",
  AUTH_PASSWORD_RESET_REQUESTED: "Password Reset Requested",
  AUTH_PASSWORD_RESET: "Password Reset",
  ADMIN_SHOW_PUBLISHED: "New Event Published",
  ADMIN_SHOW_RESET: "Event Seats Reset",
  ADMIN_WAITING_ROOM_UPDATED: "Queue Settings Updated",
  ADMIN_SCHEDULE_SYNCED: "Event Schedule Refreshed",
  CATALOG_AUTO_SYNCED: "Catalog Auto-Updated",
  SYSTEM_SEEDED: "Catalog Initialized",
  TICKET_CANCELLED_REFUNDED: "Ticket Cancelled, Refunded",
  PARTNER_LISTINGS_SYNCED: "Partner Listings Updated",
  DISTRICT_DATE_UPDATED: "Event Date Updated",
  DISTRICT_PRICE_UPDATED: "Event Prices Updated",
  DISTRICT_DATE_CHANGE_KEPT: "Date Change Not Applied",
  DISTRICT_EVENT_ENDED: "Event Ended",
};

function friendlyRole(role: string): string {
  if (role === "ADMIN") return "Organizer";
  if (role === "AUDITOR") return "Reviewer";
  if (role === "CUSTOMER") return "Member";
  if (role === "GATEWAY") return "Payment";
  return "System";
}

function eventBadgeClass(eventType: string): string {
  if (eventType.includes("CONFIRMED") || eventType.includes("LOGIN") || eventType.includes("PUBLISHED"))
    return "pill-emerald";
  if (
    eventType.includes("FAILED") ||
    eventType.includes("EXPIRED") ||
    eventType.includes("CANCELLED") ||
    eventType.includes("RESET")
  )
    return "pill-rose";
  if (eventType.includes("HELD") || eventType.includes("OUT_OF_ORDER")) return "pill-amber";
  return "pill-blue";
}

export function AuditCenter({ user, shows, activityTick, onOpenAuth }: AuditCenterProps) {
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [showFilter, setShowFilter] = useState<string>("");
  const [eventFilter, setEventFilter] = useState<string>("");
  const [actorFilter, setActorFilter] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const authorized = user !== null && (user.role === "AUDITOR" || user.role === "ADMIN");

  const fetchLogs = useCallback(async () => {
    if (!authorized) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getAuditLogs({
        showId: showFilter ? Number(showFilter) : undefined,
        eventType: eventFilter || undefined,
        actor: actorFilter.trim() || undefined,
      });
      setLogs(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load activity history.");
    } finally {
      setLoading(false);
    }
  }, [authorized, showFilter, eventFilter, actorFilter]);

  useEffect(() => {
    fetchLogs();
  }, [fetchLogs, activityTick]);

  if (!user || !authorized) {
    return (
      <div className="section-stack">
        <section className="card">
          <div className="card-header">
            <h3 className="card-title">
              <Lock size={16} color="var(--brand)" />
              Activity History · Restricted Access
            </h3>
          </div>
          <p style={{ color: "var(--ink-secondary)", fontSize: 13.5, marginTop: 0 }}>
            This section is visible only to <span className="pill pill-amber">Reviewer</span> and{" "}
            <span className="pill pill-rose">Organizer</span> accounts.
            {user
              ? ` You are currently signed in as ${user.display_name}.`
              : " Please sign in with a Reviewer or Organizer account to continue."}
          </p>
          <button type="button" className="btn btn-primary btn-sm" onClick={onOpenAuth}>
            Sign In
          </button>
        </section>
      </div>
    );
  }

  return (
    <div className="section-stack">
      <section className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <ClipboardList size={16} color="var(--blue)" />
              Activity & Compliance History
            </h3>
            <p style={{ margin: "3px 0 0", fontSize: 12, color: "var(--ink-muted)" }}>
              Complete timeline of reservations, payments, sign-ins, and event updates.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={fetchLogs}
            disabled={loading}
          >
            <RefreshCw size={12} /> {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>

        <div className="audit-filters">
          <div className="field">
            <label>Event</label>
            <select value={showFilter} onChange={(e) => setShowFilter(e.target.value)}>
              <option value="">All Events</option>
              {shows.map((s) => (
                <option key={s.id} value={String(s.id)}>
                  {s.title} ({s.city})
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label>Activity Type</label>
            <select value={eventFilter} onChange={(e) => setEventFilter(e.target.value)}>
              <option value="">All Activities</option>
              <option value="SEAT_HELD">Seats Reserved</option>
              <option value="BOOKING_CONFIRMED">Booking Confirmed</option>
              <option value="BOOKING_CANCELLED">Reservation Cancelled</option>
              <option value="HOLD_EXPIRED">Reservation Expired</option>
              <option value="PAYMENT_FAILED">Payment Failed</option>
              <option value="AUTH_LOGIN">User Signed In</option>
              <option value="AUTH_OAUTH_LOGIN">Social Sign-In</option>
              <option value="AUTH_LOGOUT">User Signed Out</option>
              <option value="AUTH_PASSWORD_RESET">Password Reset</option>
              <option value="ADMIN_SHOW_PUBLISHED">New Event Published</option>
              <option value="ADMIN_SHOW_RESET">Event Seats Reset</option>
            </select>
          </div>

          <div className="field">
            <label>User</label>
            <input
              value={actorFilter}
              onChange={(e) => setActorFilter(e.target.value)}
              placeholder="Filter by username"
            />
          </div>

          <div className="field" style={{ display: "flex", alignItems: "flex-end" }}>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ width: "100%" }}
              onClick={() => {
                setShowFilter("");
                setEventFilter("");
                setActorFilter("");
              }}
            >
              Clear Filters
            </button>
          </div>
        </div>

        {error && (
          <div className="toast-banner toast-error" style={{ marginBottom: 12 }}>
            <span>{error}</span>
          </div>
        )}

        <div className="data-table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Time</th>
                <th>Activity</th>
                <th>Person</th>
                <th>Reference</th>
                <th>Summary</th>
              </tr>
            </thead>
            <tbody>
              {logs.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ color: "var(--ink-muted)", textAlign: "center" }}>
                    No activity matches the selected filters.
                  </td>
                </tr>
              ) : (
                logs.map((row) => (
                  <tr key={row.id}>
                    <td style={{ whiteSpace: "nowrap", fontSize: 12 }}>
                      {new Date(row.created_at).toLocaleString("en-IN")}
                    </td>
                    <td>
                      <span className={`pill ${eventBadgeClass(row.event_type)}`}>
                        {EVENT_LABELS[row.event_type] ?? row.event_type}
                      </span>
                    </td>
                    <td>
                      <strong>{row.actor}</strong>{" "}
                      <span className="pill" style={{ fontSize: 10.5, padding: "2px 6px" }}>
                        {friendlyRole(row.actor_role)}
                      </span>
                    </td>
                    <td style={{ fontSize: 12 }}>
                      {row.booking_id ? `#${row.booking_id.slice(0, 8).toUpperCase()}` : "General"}
                    </td>
                    <td style={{ color: "var(--ink-secondary)" }}>{row.detail}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
