import { Users, ShieldAlert, CheckCircle2 } from "lucide-react";
import type { ShowSummary, WaitingRoomStatus } from "../types";

interface WaitingRoomBannerProps {
  show: ShowSummary;
  status: WaitingRoomStatus | null;
  isAuthenticated: boolean;
}

export function WaitingRoomBanner({
  show,
  status,
  isAuthenticated,
}: WaitingRoomBannerProps) {
  if (!show.waiting_room_enabled) {
    return null;
  }

  if (!isAuthenticated) {
    return (
      <div className="waiting-banner">
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <Users size={16} color="var(--blue)" />
          <div style={{ fontSize: 12.5 }}>
            <strong>High-Demand Event Queue:</strong> Sign in to join the queue and book tickets.
          </div>
        </div>
      </div>
    );
  }

  const queued = status && !status.admitted;

  return (
    <div className={`waiting-banner ${queued ? "queued" : ""}`}>
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        {queued ? (
          <ShieldAlert size={17} color="var(--amber)" />
        ) : (
          <CheckCircle2 size={17} color="var(--blue)" />
        )}
        <div style={{ fontSize: 12.5 }}>
          {queued ? (
            <>
              <strong>Waiting Queue:</strong> You are <strong>#{status.position}</strong> in line (
              {status.queue_length} waiting ahead).
            </>
          ) : (
            <>
              <strong>You&apos;re In!</strong> Booking open ({status?.active_shoppers ?? 1}/
              {show.waiting_room_capacity} guests currently selecting seats).
            </>
          )}
        </div>
      </div>
    </div>
  );
}
