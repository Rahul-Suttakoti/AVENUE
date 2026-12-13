import { useState } from "react";
import { RefreshCw, Layers } from "lucide-react";
import { formatINR } from "../api";
import type { Seat, SeatMapResponse, ShowSummary } from "../types";
import { StadiumBowlMap } from "./StadiumBowlMap";
import { SeatViewPreview } from "./SeatViewPreview";

interface SeatMapProps {
  seatMap: SeatMapResponse | null;
  activeUsername: string | null;
  selectedSeatIds: number[];
  onToggleSeat: (seat: Seat) => void;
  onRefreshMap: (bypassCache: boolean) => void;
  disabled: boolean;
}

function usesCircularStadium(show: ShowSummary): boolean {
  if (show.domain === "SPORTS") return true;
  if (show.domain === "CONCERTS") {
    const v = show.venue.toLowerCase();
    return (
      v.includes("stadium") ||
      v.includes("dome") ||
      v.includes("arena") ||
      v.includes("racecourse") ||
      v.includes("grounds") ||
      v.includes("lawns") ||
      v.includes("hilltop") ||
      v.includes("park") ||
      v.includes("garden")
    );
  }
  return false;
}

function tierFriendlyLabel(domain: ShowSummary["domain"], tier: string): string {
  if (domain === "MOVIES") {
    if (tier === "VIP") return "Recliner · Royal";
    if (tier === "PREMIUM") return "Executive";
    return "Classic";
  }
  if (domain === "CONCERTS" || domain === "COMEDY") {
    if (tier === "VIP") return "Fan Pit · Front Row";
    if (tier === "PREMIUM") return "Golden Circle";
    return "Grandstand";
  }
  if (tier === "VIP") return "VIP Pavilion";
  if (tier === "PREMIUM") return "Lower Bowl";
  return "Upper Bowl";
}

export function SeatMap({
  seatMap,
  activeUsername,
  selectedSeatIds,
  onToggleSeat,
  onRefreshMap,
  disabled,
}: SeatMapProps) {
  const [hoverSeatId, setHoverSeatId] = useState<number | null>(null);

  if (!seatMap) {
    return (
      <div className="card">
        <p style={{ color: "var(--ink-muted)", margin: 0 }}>Loading seats...</p>
      </div>
    );
  }

  const byRow = new Map<string, Seat[]>();
  for (const seat of seatMap.seats) {
    const arr = byRow.get(seat.row_label) ?? [];
    arr.push(seat);
    byRow.set(seat.row_label, arr);
  }
  const rowEntries = Array.from(byRow.entries());

  const tierPrice = (tierName: string) =>
    seatMap.seats.find((s) => s.tier === tierName)?.price_paise;

  const tierParts = [
    tierPrice("VIP") !== undefined
      ? `${tierFriendlyLabel(seatMap.show.domain, "VIP")} (${formatINR(tierPrice("VIP")!)})`
      : null,
    tierPrice("PREMIUM") !== undefined
      ? `${tierFriendlyLabel(seatMap.show.domain, "PREMIUM")} (${formatINR(tierPrice("PREMIUM")!)})`
      : null,
    tierPrice("STANDARD") !== undefined
      ? `${tierFriendlyLabel(seatMap.show.domain, "STANDARD")} (${formatINR(tierPrice("STANDARD")!)})`
      : null,
  ].filter(Boolean);

  const isStadium = usesCircularStadium(seatMap.show);
  const hoverSeat = hoverSeatId !== null ? seatMap.seats.find((s) => s.id === hoverSeatId) ?? null : null;
  const lastSelectedId = selectedSeatIds.length > 0 ? selectedSeatIds[selectedSeatIds.length - 1] : null;
  const lastSelectedSeat =
    lastSelectedId !== null ? seatMap.seats.find((s) => s.id === lastSelectedId) ?? null : null;
  const previewSeat = hoverSeat ?? lastSelectedSeat;
  const isMovie = seatMap.show.domain === "MOVIES";
  const isAmphitheatre = !isStadium && (seatMap.show.domain === "COMEDY" || seatMap.show.domain === "CONCERTS");

  // In movie halls, VIP/Recliner (back rows) sit at the top and Classic/Front (Rows A, B) sit closest to the bottom screen
  const displayedRowEntries = isMovie ? [...rowEntries].reverse() : rowEntries;

  const stageLabel = isMovie
    ? "All Eyes This Way · Screen"
    : "Spotlight Stage This Way";

  return (
    <div className="card">
      <div className="card-header">
        <div>
          <h3 className="card-title">
            <Layers size={16} color="var(--brand)" />
            Choose Your Seats · {seatMap.show.title}
          </h3>
          <div style={{ fontSize: 12, color: "var(--ink-muted)", marginTop: 3 }}>
            {tierParts.join(" · ")} · {seatMap.show.total_count} Total Seats
          </div>
        </div>

        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => onRefreshMap(false)}
          title="Refresh seat availability"
        >
          <RefreshCw size={12} /> Refresh
        </button>
      </div>

      <div className="seatmap-with-view">
      <div className="seatmap-main">
      {isStadium ? (
        <StadiumBowlMap
          show={seatMap.show}
          seats={seatMap.seats}
          activeUsername={activeUsername}
          selectedSeatIds={selectedSeatIds}
          onToggleSeat={onToggleSeat}
          onPreviewSeat={(seat) => setHoverSeatId(seat ? seat.id : null)}
          disabled={disabled}
        />
      ) : (
        <>
          {!isMovie && (
            <div className="screen-arc-wrap">
              <div className="screen-arc" />
              <span className="screen-label">{stageLabel}</span>
            </div>
          )}

          <div className="seat-rows">
            {displayedRowEntries.map(([rowLabel, seats], rowIdx) => {
              if (seats.length === 0) return null;
              const tier = seats[0].tier;
              const prevTier =
                rowIdx > 0 ? displayedRowEntries[rowIdx - 1][1][0]?.tier : null;
              const showTierDivider = tier !== prevTier;

              const dotColor =
                tier === "VIP" ? "#b98a4e" : tier === "PREMIUM" ? "#c8776c" : "#b5aca1";
              const splitAt = Math.ceil(seats.length / 2);
              const leftWing = seats.slice(0, splitAt);
              const rightWing = seats.slice(splitAt);
              const mid = (seats.length - 1) / 2;

              const renderSeat = (seat: Seat, seatIndexInRow: number) => {
                const isSelected = selectedSeatIds.includes(seat.id);
                const isHeldBySelf =
                  seat.status === "HELD" &&
                  activeUsername !== null &&
                  seat.held_by === activeUsername;
                const isHeldByOther =
                  seat.status === "HELD" &&
                  (activeUsername === null || seat.held_by !== activeUsername);
                const isBooked = seat.status === "BOOKED";
                const unclickable = disabled || isBooked || isHeldByOther || isHeldBySelf;

                let stateClass = "";
                if (isBooked) stateClass = "booked";
                else if (isHeldBySelf) stateClass = "held-self";
                else if (isHeldByOther) stateClass = "held-other";
                else if (isSelected) stateClass = "selected";

                const friendlyStatus = isBooked
                  ? "Sold"
                  : isHeldBySelf
                  ? "Reserved by you"
                  : isHeldByOther
                  ? "Reserved"
                  : "Available";

                // Subtle curved arc lift: downward toward bottom screen in cinema, upward toward top stage in concert/theatre
                const distNorm = mid > 0 ? (seatIndexInRow - mid) / mid : 0;
                const arcPx = isAmphitheatre
                  ? Math.round(-(distNorm * distNorm) * 14)
                  : Math.round((distNorm * distNorm) * 5);

                return (
                  <button
                    key={seat.id}
                    type="button"
                    disabled={unclickable}
                    className={`seat-btn tier-${seat.tier} ${stateClass}`}
                    style={arcPx !== 0 ? { transform: `translateY(${arcPx}px)` } : undefined}
                    onClick={() => onToggleSeat(seat)}
                    onMouseEnter={() => setHoverSeatId(seat.id)}
                    onMouseLeave={() => setHoverSeatId(null)}
                    onFocus={() => setHoverSeatId(seat.id)}
                    onBlur={() => setHoverSeatId(null)}
                    title={`${seat.label} · ${tierFriendlyLabel(seatMap.show.domain, seat.tier)} (${formatINR(
                      seat.price_paise
                    )}) · ${friendlyStatus}`}
                  >
                    <span>{seat.label}</span>
                  </button>
                );
              };

              return (
                <div key={rowLabel} style={{ width: "100%" }}>
                  {showTierDivider && (
                    <div className="tier-section-banner">
                      <span>{tierFriendlyLabel(seatMap.show.domain, tier)}</span>
                      <span style={{ color: "var(--ink-primary)", fontWeight: 700 }}>
                        {formatINR(seats[0].price_paise)}
                      </span>
                    </div>
                  )}
                  <div className="seat-row">
                    <div className="row-tag">
                      <span>Row {rowLabel}</span>
                      <span className="tier-dot" style={{ backgroundColor: dotColor }} />
                    </div>
                    <div className="seat-group">
                      {leftWing.map((s, idx) => renderSeat(s, idx))}
                    </div>
                    <div className="aisle-gap" />
                    <div className="seat-group">
                      {rightWing.map((s, idx) => renderSeat(s, splitAt + idx))}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {isMovie && (
            <div className="screen-arc-wrap screen-arc-bottom">
              <span className="screen-label">{stageLabel}</span>
              <div className="screen-arc" />
            </div>
          )}
        </>
      )}

      </div>
      <aside className="seatmap-view-col">
        <SeatViewPreview
          show={seatMap.show}
          seats={seatMap.seats}
          seat={previewSeat}
          isStadium={isStadium}
          isHover={hoverSeat !== null}
        />
      </aside>
      </div>

      <div className="legend-row">
        <span className="legend-item">
          <span className="legend-swatch" /> Available
        </span>
        <span className="legend-item">
          <span
            className="legend-swatch"
            style={{ background: "#e0362c", borderColor: "#c42b22" }}
          />
          Selected
        </span>
        <span className="legend-item">
          <span
            className="legend-swatch"
            style={{ background: "#fbf3e6", borderColor: "#b98a4e" }}
          />
          Reserved by You (5 min)
        </span>
        <span className="legend-item">
          <span
            className="legend-swatch"
            style={{ background: "#faf7f2", borderColor: "#b5aca1", borderStyle: "dashed" }}
          />
          Reserved by Others
        </span>
        <span className="legend-item">
          <span
            className="legend-swatch"
            style={{ background: "#ebe4da", borderColor: "#dcd3c6" }}
          />
          Sold
        </span>
      </div>
    </div>
  );
}
