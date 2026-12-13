import { useState } from "react";
import { AlertTriangle, CheckCircle2, FileText, X } from "lucide-react";
import { formatINR } from "../api";
import type { Booking, CancellationPreview } from "../types";

interface CancelTicketModalProps {
  open: boolean;
  booking: Booking | null;
  preview: CancellationPreview | null;
  loading: boolean;
  error: string | null;
  onClose: () => void;
  onConfirmCancel: (bookingId: string, acceptedTerms: boolean) => Promise<void>;
}

export function CancelTicketModal({
  open,
  booking,
  preview,
  loading,
  error,
  onClose,
  onConfirmCancel,
}: CancelTicketModalProps) {
  const [acceptedTerms, setAcceptedTerms] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  if (!open || !booking) return null;

  const handleConfirm = async () => {
    if (!preview?.cancellable || !acceptedTerms) return;
    setSubmitting(true);
    try {
      await onConfirmCancel(booking.id, acceptedTerms);
      setAcceptedTerms(false);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Cancel ticket confirmation">
      <div className="modal-card cancel-modal">
        <div className="cancel-modal-header">
          <div className="cancel-modal-heading">
            <h3 style={{ margin: 0, fontSize: 18, fontWeight: 800 }}>
              Cancel Confirmed Ticket
            </h3>
            <div style={{ fontSize: 12.5, color: "var(--ink-muted)", marginTop: 2 }}>
              Seats {booking.seats.map((s) => s.label).join(", ")} · Booking #{booking.id.slice(0, 8)}
            </div>
          </div>
          <button
            type="button"
            className="cancel-modal-close"
            onClick={() => {
              setAcceptedTerms(false);
              onClose();
            }}
            aria-label="Close"
          >
            <X size={16} />
          </button>
        </div>

        <div className="cancel-modal-body">

        {loading && (
          <p style={{ margin: "12px 0", fontSize: 13.5, color: "var(--ink-secondary)" }}>
            Calculating refund &amp; loading cancellation terms...
          </p>
        )}

        {error && (
          <div className="toast-banner toast-error" style={{ marginBottom: 12 }}>
            <span>{error}</span>
          </div>
        )}

        {preview && (
          <>
            <div className="cancel-breakdown-box">
              <div className="cancel-title-row">
                <strong>{preview.show_title}</strong>
                <span className={`pill ${preview.cancellable ? "pill-amber" : "pill-rose"}`}>
                  {preview.cancellable
                    ? `${preview.deduction_percent}% Cancellation Fee`
                    : "Non-Cancellable"}
                </span>
              </div>

              <div className="summary-line" style={{ fontSize: 13 }}>
                <span>Amount Paid</span>
                <span>{formatINR(preview.paid_paise)}</span>
              </div>
              <div className="summary-line" style={{ fontSize: 13, color: "var(--rose)" }}>
                <span>Cancellation Deduction ({preview.deduction_percent}%)</span>
                <span>- {formatINR(preview.deduction_paise)}</span>
              </div>
              <div className="summary-total" style={{ marginTop: 8, paddingTop: 8 }}>
                <span>Net Refund Amount</span>
                <span style={{ color: "var(--emerald)" }}>{formatINR(preview.refund_paise)}</span>
              </div>

              <div
                style={{
                  marginTop: 8,
                  fontSize: 12,
                  color: preview.cancellable ? "var(--emerald)" : "var(--rose)",
                  display: "flex",
                  alignItems: "center",
                  gap: 6,
                }}
              >
                {preview.cancellable ? <CheckCircle2 size={14} /> : <AlertTriangle size={14} />}
                <span>{preview.reason}</span>
              </div>
            </div>

            <div className="cancel-terms-box">
              <div className="cancel-terms-title">
                <FileText size={13} color="var(--brand)" /> Cancellation Terms &amp; Conditions
              </div>
              <ul className="cancel-terms-list">
                {preview.terms_and_conditions.map((line, i) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            </div>

            {preview.cancellable && (
              <label className="cancel-checkbox-row">
                <input
                  type="checkbox"
                  checked={acceptedTerms}
                  onChange={(e) => setAcceptedTerms(e.target.checked)}
                />
                <span>
                  I accept the Cancellation Terms &amp; Conditions, agree to the{" "}
                  <strong>{preview.deduction_percent}%</strong> deduction (
                  <strong>{formatINR(preview.deduction_paise)}</strong>), and understand my seats
                  will be freed immediately.
                </span>
              </label>
            )}

          </>
        )}
        </div>

        {preview && (
            <div className="cancel-modal-footer">
              <button
                type="button"
                className="btn btn-secondary"
                disabled={submitting}
                onClick={() => {
                  setAcceptedTerms(false);
                  onClose();
                }}
              >
                Keep Ticket
              </button>
              {preview.cancellable && (
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!acceptedTerms || submitting}
                  onClick={handleConfirm}
                >
                  {submitting
                    ? "Cancelling & Freeing Seats..."
                    : `Confirm Cancel · Refund ${formatINR(preview.refund_paise)}`}
                </button>
              )}
            </div>
        )}
      </div>
    </div>
  );
}
