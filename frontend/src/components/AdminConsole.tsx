import { useCallback, useEffect, useState } from "react";
import { CalendarPlus, Lock, RefreshCw, Shield, SlidersHorizontal } from "lucide-react";
import { api, formatINR } from "../api";
import { PAN_INDIA_CITIES } from "../cities";
import { PartnerListingsPanel } from "./PartnerListingsPanel";
import type { AuthUser, Booking, ShowDomain, ShowSummary } from "../types";

interface AdminConsoleProps {
  user: AuthUser | null;
  shows: ShowSummary[];
  activityTick: number; // goes up when something happened on the server
  onRefreshParent: () => Promise<void>;
  onOpenAuth: () => void;
}

function friendlyRole(role: string): string {
  if (role === "ADMIN") return "Organizer";
  if (role === "AUDITOR") return "Reviewer";
  return "Member";
}

function bookingStatusText(status: string): string {
  if (status === "PENDING") return "Reserved";
  if (status === "CONFIRMED") return "Confirmed";
  if (status === "EXPIRED") return "Expired";
  if (status === "CANCELLED") return "Cancelled";
  return status;
}

export function AdminConsole({
  user,
  shows,
  activityTick,
  onRefreshParent,
  onOpenAuth,
}: AdminConsoleProps) {
  const [showFilterQuery, setShowFilterQuery] = useState("");
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [domain, setDomain] = useState<ShowDomain>("MOVIES");
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("IMAX 3D");
  const [city, setCity] = useState("Bengaluru");
  const [venue, setVenue] = useState("PVR IMAX · Koramangala, Bengaluru");
  const [formatTag, setFormatTag] = useState("English / Hindi · 2h 30m");
  const [startsAtLocal, setStartsAtLocal] = useState(() => {
    const d = new Date(Date.now() + 24 * 3_600_000);
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(
      d.getHours()
    )}:00`;
  });
  const [totalSeats, setTotalSeats] = useState(96);
  const [vipRupees, setVipRupees] = useState(1400);
  const [premiumRupees, setPremiumRupees] = useState(750);
  const [standardRupees, setStandardRupees] = useState(420);

  const isAdmin = user?.role === "ADMIN";

  const loadAdminData = useCallback(async () => {
    if (!isAdmin) return;
    try {
      const [b, u] = await Promise.all([api.listAllBookings(), api.listUsers()]);
      setBookings(b);
      setUsers(u);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load organizer details.");
    }
  }, [isAdmin]);

  useEffect(() => {
    loadAdminData();
  }, [loadAdminData, activityTick]);

  if (!user || !isAdmin) {
    return (
      <div className="section-stack">
        <section className="card">
          <div className="card-header">
            <h3 className="card-title">
              <Lock size={16} color="var(--brand)" />
              Organizer Portal · Restricted Access
            </h3>
          </div>
          <p style={{ color: "var(--ink-secondary)", fontSize: 13.5, marginTop: 0 }}>
            Publishing new events, updating schedules, and managing seat inventory are restricted
            to <span className="pill pill-rose">Organizer</span> accounts.
          </p>
          <button type="button" className="btn btn-primary btn-sm" onClick={onOpenAuth}>
            Sign In
          </button>
        </section>
      </div>
    );
  }

  const handlePublishShow = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const created = await api.publishShow({
        domain,
        title,
        category,
        city,
        venue,
        format_tag: formatTag,
        starts_at: new Date(startsAtLocal).toISOString(),
        description: `Live ${domain.toLowerCase()} event in ${city}.`,
        vip_price_paise: vipRupees * 100,
        premium_price_paise: premiumRupees * 100,
        standard_price_paise: standardRupees * 100,
        total_seats: totalSeats,
        waiting_room_enabled: false,
        waiting_room_capacity: 30,
      });
      setTitle("");
      setMessage(`Published "${created.title}" in ${created.city} (${created.total_count} seats)!`);
      await onRefreshParent();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not publish event.");
    }
  };

  const handleRefreshSchedule = async () => {
    setError(null);
    const res = await api.refreshSchedule();
    setMessage(
      `Catalog updated (${res.added_shows} new, ${res.refreshed_shows} rolled forward, ${res.updated_shows} refreshed).`
    );
    await onRefreshParent();
  };

  const handleReset = async (showId: number) => {
    setError(null);
    setMessage(null);
    await api.resetShow(showId);
    setMessage("All seats for this event have been reset to Available.");
    await Promise.all([onRefreshParent(), loadAdminData()]);
  };

  const handleToggleQueue = async (show: ShowSummary, enabled: boolean, cap: number) => {
    setError(null);
    await api.configureWaitingRoom(show.id, enabled, cap);
    setMessage(`Updated waiting queue for "${show.title}".`);
    await onRefreshParent();
  };

  return (
    <div className="section-stack">
      {message && (
        <div className="toast-banner toast-success" style={{ marginTop: 0 }}>
          <span>{message}</span>
        </div>
      )}
      {error && (
        <div className="toast-banner toast-error" style={{ marginTop: 0 }}>
          <span>{error}</span>
        </div>
      )}

      {/* Publish New Event */}
      <section className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <CalendarPlus size={16} color="var(--brand)" />
              Publish New Event
            </h3>
            <p style={{ margin: "3px 0 0", fontSize: 12, color: "var(--ink-muted)" }}>
              Add new movies, concerts, sports matches, or comedy shows for any city in India.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={handleRefreshSchedule}
          >
            <RefreshCw size={12} /> Refresh Dates
          </button>
        </div>

        <form onSubmit={handlePublishShow} className="audit-filters">
          <div className="field">
            <label>Category Tab</label>
            <select value={domain} onChange={(e) => setDomain(e.target.value as ShowDomain)}>
              <option value="MOVIES">Movies</option>
              <option value="CONCERTS">Concerts</option>
              <option value="SPORTS">Sports</option>
              <option value="COMEDY">Comedy & Theatre</option>
            </select>
          </div>
          <div className="field">
            <label>Event / Movie Title</label>
            <input
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Shreya Ghoshal Live"
            />
          </div>
          <div className="field">
            <label>Genre / Format</label>
            <input
              required
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              placeholder="e.g. IMAX 3D, Live Tour"
            />
          </div>
          <div className="field">
            <label>City (Any Indian City)</label>
            <input
              required
              list="pan-india-cities"
              value={city}
              onChange={(e) => setCity(e.target.value)}
              placeholder="e.g. Mumbai, Kochi, Jaipur"
            />
            <datalist id="pan-india-cities">
              {PAN_INDIA_CITIES.map((c) => (
                <option key={c} value={c} />
              ))}
            </datalist>
          </div>
          <div className="field">
            <label>Venue</label>
            <input required value={venue} onChange={(e) => setVenue(e.target.value)} />
          </div>
          <div className="field">
            <label>Language / Duration</label>
            <input required value={formatTag} onChange={(e) => setFormatTag(e.target.value)} />
          </div>
          <div className="field">
            <label>Event Date & Time</label>
            <input
              required
              type="datetime-local"
              value={startsAtLocal}
              onChange={(e) => setStartsAtLocal(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Total Seats (10–500)</label>
            <input
              type="number"
              min={10}
              max={500}
              value={totalSeats}
              onChange={(e) => setTotalSeats(Number(e.target.value))}
            />
          </div>
          <div className="field">
            <label>VIP / Premium / Std (₹)</label>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 4 }}>
              <input
                type="number"
                min={100}
                value={vipRupees}
                onChange={(e) => setVipRupees(Number(e.target.value))}
                title="VIP Price"
              />
              <input
                type="number"
                min={100}
                value={premiumRupees}
                onChange={(e) => setPremiumRupees(Number(e.target.value))}
                title="Premium Price"
              />
              <input
                type="number"
                min={50}
                value={standardRupees}
                onChange={(e) => setStandardRupees(Number(e.target.value))}
                title="Standard Price"
              />
            </div>
          </div>
          <div style={{ gridColumn: "1 / -1" }}>
            <button type="submit" className="btn btn-primary btn-sm">
              <CalendarPlus size={13} /> Publish Event ({totalSeats} Seats)
            </button>
          </div>
        </form>
      </section>

      {/* Partner Listings Connector */}
      <PartnerListingsPanel onSynced={onRefreshParent} />

      {/* Account Permissions Overview */}
      <section className="card">
        <div className="card-header">
          <h3 className="card-title">
            <Shield size={16} color="var(--brand)" />
            Account Roles & Permissions
          </h3>
        </div>
        <div className="rbac-matrix">
          <div className="rbac-card">
            <h4>
              <span className="pill pill-blue">Member</span>
            </h4>
            <ul>
              <li>Browse movies, concerts, sports & comedy across India</li>
              <li>Reserve, cancel, and pay for personal bookings</li>
              <li>Cannot view private activity logs or edit events</li>
            </ul>
          </div>
          <div className="rbac-card">
            <h4>
              <span className="pill pill-amber">Reviewer</span>
            </h4>
            <ul>
              <li>Full read access to Activity History</li>
              <li>Inspect recent bookings across all events</li>
              <li>Read-only role (cannot book seats or alter events)</li>
            </ul>
          </div>
          <div className="rbac-card">
            <h4>
              <span className="pill pill-rose">Organizer</span>
            </h4>
            <ul>
              <li>Publish new events in any Indian city</li>
              <li>Reset seating, manage queues & view Activity History</li>
              <li>Cannot reserve or buy customer tickets</li>
            </ul>
          </div>
        </div>
      </section>

      {/* Event Controls */}
      <section className="card">
        <div className="card-header">
          <h3 className="card-title">
            <SlidersHorizontal size={16} color="var(--blue)" />
            Active Events & Seating Controls ({shows.length} showtimes)
          </h3>
          <div className="search-pill">
            <input
              type="search"
              value={showFilterQuery}
              onChange={(e) => setShowFilterQuery(e.target.value)}
              placeholder="Filter by title, city, venue..."
            />
          </div>
        </div>
        <div className="data-table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Event & Time</th>
                <th>City & Venue</th>
                <th>Seats</th>
                <th>Queue</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {shows
                .filter((s) => {
                  const q = showFilterQuery.trim().toLowerCase();
                  if (!q) return true;
                  return (
                    s.title.toLowerCase().includes(q) ||
                    s.city.toLowerCase().includes(q) ||
                    s.venue.toLowerCase().includes(q)
                  );
                })
                .slice(0, 30)
                .map((s) => (
                <tr key={s.id}>
                  <td>
                    <strong>{s.title}</strong>
                    {s.external_source && (
                      <span className="pill pill-blue" style={{ marginLeft: 6, padding: "1px 7px", fontSize: 10.5 }}>
                        Partner
                      </span>
                    )}
                    <div style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
                      {s.category} ·{" "}
                      {new Date(s.starts_at).toLocaleString("en-IN", {
                        day: "numeric",
                        month: "short",
                        hour: "numeric",
                        minute: "2-digit",
                      })}
                    </div>
                  </td>
                  <td>
                    {s.city} · <span style={{ color: "var(--ink-muted)" }}>{s.venue}</span>
                  </td>
                  <td>
                    {s.available_count} Free · {s.held_count} Reserved · {s.booked_count} Sold
                  </td>
                  <td>
                    {s.waiting_room_enabled ? `On (${s.waiting_room_capacity} max)` : "Off"}
                  </td>
                  <td style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => handleReset(s.id)}
                    >
                      <RefreshCw size={12} /> Reset Seats
                    </button>
                    <button
                      type="button"
                      className="btn btn-soft-amber btn-sm"
                      onClick={() =>
                        handleToggleQueue(s, !s.waiting_room_enabled, s.waiting_room_enabled ? 25 : 1)
                      }
                    >
                      {s.waiting_room_enabled ? "Turn Off Queue" : "Enable Queue"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Recent Bookings Overview */}
      <section className="card">
        <div className="card-header">
          <h3 className="card-title">Recent Reservations & Bookings</h3>
        </div>
        <div className="data-table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Booking Ref</th>
                <th>Member</th>
                <th>Seats</th>
                <th>Total</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {bookings.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ color: "var(--ink-muted)", textAlign: "center" }}>
                    No bookings recorded yet.
                  </td>
                </tr>
              ) : (
                bookings.slice(0, 15).map((b) => (
                  <tr key={b.id}>
                    <td className="mono">#{b.id.slice(0, 8).toUpperCase()}</td>
                    <td>{b.user_id}</td>
                    <td>{b.seats.map((s) => s.label).join(", ")}</td>
                    <td>{formatINR(b.total_paise)}</td>
                    <td>
                      <span className="pill">{bookingStatusText(b.status)}</span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Registered Members */}
      <section className="card">
        <div className="card-header">
          <h3 className="card-title">Registered Accounts</h3>
        </div>
        <div className="data-table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Username</th>
                <th>Name</th>
                <th>Role</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id}>
                  <td className="mono">{u.username}</td>
                  <td>{u.display_name}</td>
                  <td>
                    <span className="pill">{friendlyRole(u.role)}</span>
                  </td>
                  <td>{u.is_active ? "Active" : "Disabled"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
