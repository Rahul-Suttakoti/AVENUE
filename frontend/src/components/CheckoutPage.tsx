import { useEffect, useState } from "react";
import {
  ArrowLeft,
  Calendar,
  CheckCircle2,
  Clock,
  CreditCard,
  MapPin,
  Trash2,
} from "lucide-react";
import { formatINR } from "../api";
import type { Booking, ShowSummary } from "../types";

interface CheckoutPageProps {
  booking: Booking;
  show: ShowSummary | null;
  preferredLanguage?: string | null;
  onBackToSeats: () => void;
  onBackToShows: () => void;
  onCancelReservation: (bookingId: string) => Promise<void>;
  onRequestCancelConfirmed: (booking: Booking) => void;
  onCompletePayment: (bookingId: string, idempotencyKey: string) => Promise<Booking | null>;
}

function parseUtcMs(iso: string): number {
  const hasTz = /(?:Z|[+-]\d{2}:\d{2})$/.test(iso);
  return new Date(hasTz ? iso : `${iso}Z`).getTime();
}

function Countdown({ heldUntil }: { heldUntil: string }) {
  const [secondsLeft, setSecondsLeft] = useState<number>(() =>
    Math.max(0, Math.floor((parseUtcMs(heldUntil) - Date.now()) / 1000))
  );

  useEffect(() => {
    const update = () => {
      setSecondsLeft(Math.max(0, Math.floor((parseUtcMs(heldUntil) - Date.now()) / 1000)));
    };
    update();
    const id = window.setInterval(update, 1000);
    return () => window.clearInterval(id);
  }, [heldUntil]);

  const mins = String(Math.floor(secondsLeft / 60)).padStart(2, "0");
  const secs = String(secondsLeft % 60).padStart(2, "0");
  return (
    <span className="countdown-badge mono">
      <Clock size={12} style={{ verticalAlign: "-1px", marginRight: 4 }} />
      {mins}:{secs} left
    </span>
  );
}

export function CheckoutPage({
  booking,
  show,
  preferredLanguage,
  onBackToSeats,
  onBackToShows,
  onCancelReservation,
  onRequestCancelConfirmed,
  onCompletePayment,
}: CheckoutPageProps) {
  const [payMethod, setPayMethod] = useState<"UPI" | "Card" | "NetBanking">("UPI");
  const [paymentKey] = useState(() => `pay_${booking.id.slice(0, 8)}_${Date.now().toString(36)}`);
  const [paying, setPaying] = useState(false);

  const isConfirmed = booking.status === "CONFIRMED";
  const isCancelled = booking.status === "CANCELLED";
  const isPending = booking.status === "PENDING";

  const handlePay = async () => {
    setPaying(true);
    try {
      await onCompletePayment(booking.id, paymentKey);
    } finally {
      setPaying(false);
    }
  };

  return (
    <div className="checkout-wrap">
      <div className="subpage-header">
        <button
          type="button"
          className="back-btn"
          onClick={isConfirmed || isCancelled ? onBackToShows : onBackToSeats}
        >
          <ArrowLeft size={14} />
          {isConfirmed || isCancelled ? "Explore More Events" : "Back to Seat Map"}
        </button>
      </div>

      <section className="ticket-card">
        <div className="ticket-card-top">
          <div className="card-header" style={{ marginBottom: 10 }}>
            <div>
              <h2 className="card-title" style={{ fontSize: 18 }}>
                {isConfirmed
                  ? "Your Ticket Pass"
                  : isCancelled
                  ? "Cancelled Ticket Summary"
                  : "Review & Pay"}
              </h2>
              {show && (
                <div style={{ fontSize: 12.5, color: "var(--ink-muted)", marginTop: 4 }}>
                  <MapPin size={12} style={{ verticalAlign: "-2px", marginRight: 4 }} />
                  {show.title}
                  {preferredLanguage ? ` (${preferredLanguage})` : ""} · {show.venue}
                </div>
              )}
            </div>
            {isPending && <Countdown heldUntil={booking.held_until} />}
            {isConfirmed && <span className="pill pill-emerald">Confirmed</span>}
            {isCancelled && <span className="pill pill-rose">Cancelled · Refunded</span>}
          </div>

          {show && (
            <div style={{ fontSize: 12.5, color: "var(--ink-secondary)" }}>
              <Calendar size={12} style={{ verticalAlign: "-2px", marginRight: 5 }} />
              {new Date(show.starts_at).toLocaleString("en-IN", {
                dateStyle: "full",
                timeStyle: "short",
              })}{" "}
              · {show.city}
            </div>
          )}
        </div>

        <div className="ticket-perforation" />

        <div className="ticket-card-bottom">
          {isCancelled && (
            <div className="cancel-breakdown-box" style={{ marginBottom: 14 }}>
              <div style={{ fontWeight: 700, fontSize: 13.5, marginBottom: 6 }}>
                Ticket Cancelled &amp; Seats Released
              </div>
              <div className="summary-line" style={{ fontSize: 13 }}>
                <span>Original Amount Paid</span>
                <span>{formatINR(booking.total_paise)}</span>
              </div>
              <div className="summary-line" style={{ fontSize: 13, color: "var(--rose)" }}>
                <span>Cancellation Fee ({booking.deduction_percent ?? 0}%)</span>
                <span>- {formatINR(booking.deduction_paise ?? 0)}</span>
              </div>
              <div className="summary-total" style={{ marginTop: 6, paddingTop: 6 }}>
                <span>Refund Initiated</span>
                <span style={{ color: "var(--emerald)" }}>
                  {formatINR(booking.refund_paise ?? 0)}
                </span>
              </div>
            </div>
          )}

          {isConfirmed && (
            <div className="ticket-confirmed-box">
              <div style={{ display: "flex", alignItems: "center", gap: 8, color: "#065f46" }}>
                <CheckCircle2 size={18} />
                <strong>Booking Confirmed! Your seats are locked in.</strong>
              </div>
              <div style={{ fontSize: 12.5, color: "var(--emerald)", marginTop: 6 }}>
                Booking Reference:{" "}
                <span className="mono" style={{ fontWeight: 700 }}>
                  #{booking.id.slice(0, 8).toUpperCase()}
                </span>
              </div>
            </div>
          )}

          <div>
            {booking.seats.map((s) => (
              <div key={s.seat_id} className="summary-line">
                <span>
                  Seat <strong>{s.label}</strong> ({s.tier})
                </span>
                <span>{formatINR(s.price_paise)}</span>
              </div>
            ))}
            <div className="summary-total">
              <span>Total {isConfirmed ? "Paid" : "Payable"}</span>
              <span>{formatINR(booking.total_paise)}</span>
            </div>
          </div>

          {isPending && (
            <>
              <div style={{ marginTop: 18 }}>
                <div style={{ fontSize: 12.5, fontWeight: 700, color: "var(--ink-secondary)" }}>
                  Choose Payment Option
                </div>
                <div className="pay-methods">
                  {(["UPI", "Card", "NetBanking"] as const).map((m) => (
                    <button
                      key={m}
                      type="button"
                      className={`pay-method-btn ${payMethod === m ? "active" : ""}`}
                      onClick={() => setPayMethod(m)}
                    >
                      {m}
                    </button>
                  ))}
                </div>
              </div>

              <div style={{ display: "flex", gap: 10 }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  style={{ flex: 1 }}
                  disabled={paying}
                  onClick={handlePay}
                >
                  <CreditCard size={15} />
                  {paying
                    ? "Processing Payment..."
                    : `Pay ${formatINR(booking.total_paise)} via ${payMethod}`}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={paying}
                  onClick={() => onCancelReservation(booking.id)}
                >
                  <Trash2 size={14} /> Cancel
                </button>
              </div>
            </>
          )}

          {isConfirmed && (
            <div style={{ marginTop: 18, display: "flex", gap: 10 }}>
              <button
                type="button"
                className="btn btn-primary"
                style={{ flex: 1 }}
                onClick={onBackToShows}
              >
                Explore More Shows
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => onRequestCancelConfirmed(booking)}
              >
                <Trash2 size={14} /> Cancel Ticket
              </button>
            </div>
          )}

          {isCancelled && (
            <div style={{ marginTop: 18 }}>
              <button
                type="button"
                className="btn btn-primary"
                style={{ width: "100%" }}
                onClick={onBackToShows}
              >
                Book Another Show
              </button>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
