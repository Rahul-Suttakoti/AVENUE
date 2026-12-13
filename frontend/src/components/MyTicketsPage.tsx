import { CreditCard, Ticket, Trash2 } from "lucide-react";
import { formatINR } from "../api";
import type { Booking, ShowSummary } from "../types";

interface MyTicketsPageProps {
  bookings: Booking[];
  shows: ShowSummary[];
  onResumePayment: (booking: Booking) => void;
  onCancelBooking: (bookingId: string) => void;
  onRequestCancelConfirmed: (booking: Booking) => void;
  onExploreEvents: () => void;
}

function statusLabel(status: string): string {
  if (status === "PENDING") return "Reserved";
  if (status === "CONFIRMED") return "Confirmed";
  if (status === "EXPIRED") return "Expired";
  if (status === "CANCELLED") return "Cancelled";
  return status;
}

export function MyTicketsPage({
  bookings,
  shows,
  onResumePayment,
  onCancelBooking,
  onRequestCancelConfirmed,
  onExploreEvents,
}: MyTicketsPageProps) {
  const showMap = new Map(shows.map((s) => [s.id, s]));

  return (
    <div className="section-stack">
      <section className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <Ticket size={16} color="var(--brand)" />
              My Tickets & Reservations
            </h3>
            <p style={{ margin: "3px 0 0", fontSize: 12, color: "var(--ink-muted)" }}>
              Complete pending payments or view your confirmed bookings.
            </p>
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onExploreEvents}>
            Explore Events
          </button>
        </div>

        {bookings.length === 0 ? (
          <p style={{ margin: 0, color: "var(--ink-muted)", fontSize: 13 }}>
            You don&apos;t have any reservations or tickets yet.
          </p>
        ) : (
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Event</th>
                  <th>Seats</th>
                  <th>Total</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {bookings.map((b) => {
                  const show = showMap.get(b.show_id);
                  const isPending = b.status === "PENDING";
                  const isConfirmed = b.status === "CONFIRMED";
                  const isRefunded = b.status === "CANCELLED" && b.refund_paise != null;
                  return (
                    <tr key={b.id}>
                      <td>
                        <strong>{show ? show.title : `Event #${b.show_id}`}</strong>
                        {show && (
                          <div style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
                            {show.venue.includes(show.city) ? show.venue : `${show.venue} · ${show.city}`}
                          </div>
                        )}
                        {isRefunded && (
                          <div style={{ fontSize: 11.5, color: "var(--emerald)", marginTop: 2 }}>
                            Refunded {formatINR(b.refund_paise!)} ({b.deduction_percent ?? 0}% fee deducted)
                          </div>
                        )}
                      </td>
                      <td>{b.seats.map((s) => s.label).join(", ")}</td>
                      <td>{formatINR(b.total_paise)}</td>
                      <td>
                        <span
                          className={`pill ${
                            isConfirmed
                              ? "pill-emerald"
                              : isPending
                              ? "pill-amber"
                              : "pill-rose"
                          }`}
                        >
                          {statusLabel(b.status)}
                        </span>
                      </td>
                      <td style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        {isPending ? (
                          <>
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              onClick={() => onResumePayment(b)}
                            >
                              <CreditCard size={12} /> Pay Now
                            </button>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => onCancelBooking(b.id)}
                            >
                              <Trash2 size={12} /> Cancel
                            </button>
                          </>
                        ) : isConfirmed ? (
                          <>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => onResumePayment(b)}
                            >
                              View Ticket
                            </button>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => onRequestCancelConfirmed(b)}
                            >
                              <Trash2 size={12} /> Cancel Ticket
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => onResumePayment(b)}
                          >
                            View Summary
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
