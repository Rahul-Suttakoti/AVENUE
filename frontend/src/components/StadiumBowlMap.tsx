import { useEffect, useMemo, useState } from "react";
import { Compass } from "lucide-react";
import { formatINR } from "../api";
import type { Seat, ShowSummary } from "../types";

interface StadiumBowlMapProps {
  show: ShowSummary;
  seats: Seat[];
  activeUsername: string | null;
  selectedSeatIds: number[];
  onToggleSeat: (seat: Seat) => void;
  onPreviewSeat?: (seat: Seat | null) => void;
  disabled: boolean;
}

type StandDirection = "NORTH" | "EAST" | "SOUTH" | "WEST";
type TierKey = "VIP" | "PREMIUM" | "STANDARD";

interface StandBlock {
  id: string;
  direction: StandDirection;
  shortDir: string;
  label: string;
  tier: TierKey;
  tierLabel: string;
  pricePaise: number;
  rows: { rowLabel: string; seats: Seat[] }[];
  allSeats: Seat[];
  availableCount: number;
}

const DIRECTIONS: {
  key: StandDirection;
  short: string;
  title: string;
  startDeg: number;
  endDeg: number;
  midDeg: number;
}[] = [
  { key: "NORTH", short: "NORTH", title: "North Pavilion", startDeg: -130, endDeg: -50, midDeg: -90 },
  { key: "EAST", short: "EAST", title: "East Stand", startDeg: -40, endDeg: 40, midDeg: 0 },
  { key: "SOUTH", short: "SOUTH", title: "South Pavilion", startDeg: 50, endDeg: 130, midDeg: 90 },
  { key: "WEST", short: "WEST", title: "West Stand", startDeg: 140, endDeg: 220, midDeg: 180 },
];

const TIER_RINGS: {
  key: TierKey;
  title: string;
  rIn: number;
  rOut: number;
  fill: string;
  stroke: string;
  activeFill: string;
  text: string;
}[] = [
  {
    key: "VIP",
    title: "VIP Hospitality",
    rIn: 96,
    rOut: 140,
    fill: "#f5e9d6",
    stroke: "#b98a4e",
    activeFill: "#9a6c32",
    text: "#6b4a1f",
  },
  {
    key: "PREMIUM",
    title: "Lower Bowl",
    rIn: 147,
    rOut: 196,
    fill: "#f8e4e0",
    stroke: "#c8776c",
    activeFill: "#c42b22",
    text: "#7d2a22",
  },
  {
    key: "STANDARD",
    title: "Upper Tier",
    rIn: 203,
    rOut: 254,
    fill: "#f3efe8",
    stroke: "#a89e92",
    activeFill: "#17120f",
    text: "#5a524b",
  },
];

function polarToCartesian(cx: number, cy: number, r: number, deg: number) {
  const rad = (deg * Math.PI) / 180;
  return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
}

function annularSectorPath(
  cx: number,
  cy: number,
  rIn: number,
  rOut: number,
  startDeg: number,
  endDeg: number
): string {
  const p1 = polarToCartesian(cx, cy, rOut, startDeg);
  const p2 = polarToCartesian(cx, cy, rOut, endDeg);
  const p3 = polarToCartesian(cx, cy, rIn, endDeg);
  const p4 = polarToCartesian(cx, cy, rIn, startDeg);
  const largeArc = endDeg - startDeg > 180 ? 1 : 0;

  return [
    `M ${p1.x.toFixed(2)} ${p1.y.toFixed(2)}`,
    `A ${rOut} ${rOut} 0 ${largeArc} 1 ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`,
    `L ${p3.x.toFixed(2)} ${p3.y.toFixed(2)}`,
    `A ${rIn} ${rIn} 0 ${largeArc} 0 ${p4.x.toFixed(2)} ${p4.y.toFixed(2)}`,
    "Z",
  ].join(" ");
}

function getArenaKind(show: ShowSummary): "cricket" | "football" | "tennis" | "concert" {
  const txt = `${show.title} ${show.category} ${show.venue}`.toLowerCase();
  if (show.domain === "CONCERTS") return "concert";
  if (txt.includes("football") || txt.includes("isl") || txt.includes("derby")) return "football";
  if (txt.includes("tennis")) return "tennis";
  return "cricket";
}

export function StadiumBowlMap({
  show,
  seats,
  activeUsername,
  selectedSeatIds,
  onToggleSeat,
  onPreviewSeat,
  disabled,
}: StadiumBowlMapProps) {
  const arenaKind = getArenaKind(show);

  // Partition all DB seats cleanly into 12 Stand Blocks (4 directions x 3 price tiers)
  const standBlocks = useMemo<StandBlock[]>(() => {
    const byTier = new Map<TierKey, Map<string, Seat[]>>();
    for (const t of ["VIP", "PREMIUM", "STANDARD"] as TierKey[]) {
      byTier.set(t, new Map());
    }
    for (const seat of seats) {
      const tierKey: TierKey =
        seat.tier === "VIP" || seat.tier === "PREMIUM" ? seat.tier : "STANDARD";
      const tierRows = byTier.get(tierKey)!;
      const list = tierRows.get(seat.row_label) ?? [];
      list.push(seat);
      tierRows.set(seat.row_label, list);
    }

    const blocks: StandBlock[] = [];
    for (const tierCfg of TIER_RINGS) {
      const tierRows = byTier.get(tierCfg.key)!;
      const rowEntries = Array.from(tierRows.entries());
      if (rowEntries.length === 0) continue;

      for (let dIdx = 0; dIdx < DIRECTIONS.length; dIdx++) {
        const dir = DIRECTIONS[dIdx];
        const standRows: { rowLabel: string; seats: Seat[] }[] = [];
        const allBlockSeats: Seat[] = [];

        for (const [rowLabel, rowSeats] of rowEntries) {
          const total = rowSeats.length;
          const start = Math.floor((dIdx * total) / 4);
          const end = Math.floor(((dIdx + 1) * total) / 4);
          const slice = rowSeats.slice(start, end);
          if (slice.length > 0) {
            standRows.push({ rowLabel, seats: slice });
            allBlockSeats.push(...slice);
          }
        }

        if (allBlockSeats.length > 0) {
          blocks.push({
            id: `${dir.key}-${tierCfg.key}`,
            direction: dir.key,
            shortDir: dir.short,
            label: `${dir.title} · ${tierCfg.title}`,
            tier: tierCfg.key,
            tierLabel: tierCfg.title,
            pricePaise: allBlockSeats[0].price_paise,
            rows: standRows,
            allSeats: allBlockSeats,
            availableCount: allBlockSeats.filter((s) => s.status === "AVAILABLE").length,
          });
        }
      }
    }
    return blocks;
  }, [seats]);

  const [activeBlockId, setActiveBlockId] = useState<string>(
    () => standBlocks.find((b) => b.availableCount > 0)?.id ?? standBlocks[0]?.id ?? ""
  );

  useEffect(() => {
    if (!standBlocks.some((b) => b.id === activeBlockId)) {
      setActiveBlockId(
        standBlocks.find((b) => b.availableCount > 0)?.id ?? standBlocks[0]?.id ?? ""
      );
    }
  }, [standBlocks, activeBlockId]);

  const activeBlock =
    standBlocks.find((b) => b.id === activeBlockId) ?? standBlocks[0] ?? null;

  const selectedInBlock = useMemo(() => {
    const map = new Map<string, number>();
    for (const b of standBlocks) {
      const cnt = b.allSeats.filter((s) => selectedSeatIds.includes(s.id)).length;
      if (cnt > 0) map.set(b.id, cnt);
    }
    return map;
  }, [standBlocks, selectedSeatIds]);

  const cx = 280;
  const cy = 280;

  return (
    <div className="stadium-split-layout">
      {/* Left: Real Circular Bowl Stand Architecture Map */}
      <div className="stadium-bowl-pane">
        <div className="stadium-pane-hint">
          <Compass size={13} color="var(--brand)" />
          <span>Tap any stand section on the circular stadium map to pick exact seats</span>
        </div>

        <svg
          viewBox="0 0 560 560"
          className="stadium-svg"
          role="img"
          aria-label={`Circular stadium seating stands for ${show.venue}`}
        >
          {/* Outer Stadium Roof & Floodlight Pylons */}
          <circle cx={cx} cy={cy} r={266} fill="#f8f5f0" stroke="#dcd3c6" strokeWidth={2} />
          <circle cx={cx} cy={cy} r={258} fill="#ffffff" stroke="#ebe4da" strokeWidth={1} />

          {/* Corner Floodlight Towers */}
          {[45, 135, 225, 315].map((ang) => {
            const tower = polarToCartesian(cx, cy, 265, ang);
            return (
              <g key={ang}>
                <circle cx={tower.x} cy={tower.y} r={8} fill="#ebe4da" stroke="#b5aca1" strokeWidth={1.2} />
                <circle cx={tower.x} cy={tower.y} r={3.5} fill="#fbbf24" />
              </g>
            );
          })}

          {/* 12 Colored Stand Wedges */}
          {standBlocks.map((block) => {
            const dirCfg = DIRECTIONS.find((d) => d.key === block.direction)!;
            const tierCfg = TIER_RINGS.find((t) => t.key === block.tier)!;
            const isSelected = activeBlock?.id === block.id;
            const isSoldOut = block.availableCount === 0;
            const pickedHere = selectedInBlock.get(block.id) ?? 0;

            const dPath = annularSectorPath(
              cx,
              cy,
              tierCfg.rIn,
              tierCfg.rOut,
              dirCfg.startDeg,
              dirCfg.endDeg
            );
            const rMid = (tierCfg.rIn + tierCfg.rOut) / 2;
            const labelPos = polarToCartesian(cx, cy, rMid, dirCfg.midDeg);
            // Side stands are narrow, so their labels run along the stand.
            const labelTurn =
              block.direction === "EAST" ? 90 : block.direction === "WEST" ? -90 : 0;
            const labelTransform = `rotate(${labelTurn} ${labelPos.x} ${labelPos.y})`;

            const fillColor = isSoldOut
              ? "#e2e8f0"
              : isSelected
              ? tierCfg.activeFill
              : tierCfg.fill;
            const strokeColor = isSelected ? "#17120f" : tierCfg.stroke;
            const labelTextColor = isSelected ? "#ffffff" : isSoldOut ? "#94a3b8" : tierCfg.text;

            return (
              <g
                key={block.id}
                style={{ cursor: "pointer" }}
                onClick={() => setActiveBlockId(block.id)}
              >
                <title>
                  {`${block.label} · ${formatINR(block.pricePaise)} · ${block.availableCount} seats left`}
                </title>
                <path
                  d={dPath}
                  fill={fillColor}
                  stroke={strokeColor}
                  strokeWidth={isSelected ? 2.6 : 1.4}
                />
                <text
                  x={labelPos.x}
                  transform={labelTransform}
                  y={labelPos.y - 6}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fill={labelTextColor}
                  fontSize={9.5}
                  fontWeight={800}
                  style={{ pointerEvents: "none" }}
                >
                  {block.shortDir} · {block.tier === "VIP" ? "VIP" : block.tier === "PREMIUM" ? "LOWER" : "UPPER"}
                </text>
                <text
                  x={labelPos.x}
                  transform={labelTransform}
                  y={labelPos.y + 7}
                  textAnchor="middle"
                  dominantBaseline="central"
                  fill={labelTextColor}
                  fontSize={8.5}
                  fontWeight={700}
                  style={{ pointerEvents: "none" }}
                >
                  {isSoldOut
                    ? "Sold Out"
                    : pickedHere > 0
                    ? `${pickedHere} picked`
                    : `${formatINR(block.pricePaise)} · ${block.availableCount}`}
                </text>
              </g>
            );
          })}

          {/* Center Field / Pitch / Concert 360° Stage */}
          {arenaKind === "concert" ? (
            <g>
              <circle cx={cx} cy={cy} r={86} fill="#fff1f2" stroke="#fda4af" strokeWidth={2} />
              <circle cx={cx} cy={cy} r={48} fill="#ffe4e6" stroke="#fb7185" strokeWidth={1.5} />
              <rect x={cx - 7} y={cy - 76} width={14} height={152} rx={7} fill="#e11d48" opacity={0.18} />
              <rect x={cx - 76} y={cy - 7} width={152} height={14} rx={7} fill="#e11d48" opacity={0.18} />
              <circle cx={cx} cy={cy} r={26} fill="#e11d48" />
              <text
                x={cx}
                y={cy}
                textAnchor="middle"
                dominantBaseline="central"
                fill="#ffffff"
                fontSize={8.5}
                fontWeight={800}
              >
                STAGE
              </text>
            </g>
          ) : (
            <g>
              <circle cx={cx} cy={cy} r={86} fill="#cfe3cf" stroke="#8fb893" strokeWidth={2} />
              <circle
                cx={cx}
                cy={cy}
                r={58}
                fill="none"
                stroke="#ffffff"
                strokeWidth={1.4}
                strokeDasharray="4 3"
              />
              {arenaKind === "cricket" && (
                <g>
                  <rect
                    x={cx - 11}
                    y={cy - 34}
                    width={22}
                    height={68}
                    rx={3}
                    fill="#fef3c7"
                    stroke="#d97706"
                    strokeWidth={1}
                  />
                  <line x1={cx - 14} y1={cy - 22} x2={cx + 14} y2={cy - 22} stroke="#ffffff" strokeWidth={1.5} />
                  <line x1={cx - 14} y1={cy + 22} x2={cx + 14} y2={cy + 22} stroke="#ffffff" strokeWidth={1.5} />
                  <text
                    x={cx}
                    y={cy}
                    textAnchor="middle"
                    dominantBaseline="central"
                    fill="#92400e"
                    fontSize={8}
                    fontWeight={800}
                  >
                    PITCH
                  </text>
                </g>
              )}
              {arenaKind === "football" && (
                <g>
                  <rect
                    x={cx - 48}
                    y={cy - 34}
                    width={96}
                    height={68}
                    rx={3}
                    fill="none"
                    stroke="#ffffff"
                    strokeWidth={1.5}
                  />
                  <line x1={cx} y1={cy - 34} x2={cx} y2={cy + 34} stroke="#ffffff" strokeWidth={1.5} />
                  <circle cx={cx} cy={cy} r={14} fill="none" stroke="#ffffff" strokeWidth={1.5} />
                  <text
                    x={cx}
                    y={cy}
                    textAnchor="middle"
                    dominantBaseline="central"
                    fill="#166534"
                    fontSize={8}
                    fontWeight={800}
                  >
                    FIELD
                  </text>
                </g>
              )}
              {arenaKind === "tennis" && (
                <g>
                  <rect
                    x={cx - 42}
                    y={cy - 24}
                    width={84}
                    height={48}
                    rx={3}
                    fill="#cfe3cf"
                    stroke="#5f8f63"
                    strokeWidth={1.2}
                  />
                  <line x1={cx} y1={cy - 24} x2={cx} y2={cy + 24} stroke="#ffffff" strokeWidth={1.6} />
                  <line x1={cx - 42} y1={cy - 15} x2={cx + 42} y2={cy - 15} stroke="#ffffff" strokeWidth={1} />
                  <line x1={cx - 42} y1={cy + 15} x2={cx + 42} y2={cy + 15} stroke="#ffffff" strokeWidth={1} />
                </g>
              )}
            </g>
          )}
        </svg>
      </div>

      {/* Right: Real Stand Seating Block for the Selected Wedge */}
      <div className="stand-detail-pane">
        {activeBlock && (
          <>
            <div className="stand-detail-head">
              <div>
                <h4 style={{ margin: "0 0 3px", fontSize: 16, fontWeight: 800 }}>
                  {activeBlock.label}
                </h4>
                <div style={{ fontSize: 12.5, color: "var(--ink-secondary)" }}>
                  <strong style={{ color: "var(--ink-primary)" }}>
                    {formatINR(activeBlock.pricePaise)}
                  </strong>{" "}
                  per seat · {activeBlock.availableCount} of {activeBlock.allSeats.length} available
                </div>
              </div>
              <span className="pill pill-blue">{activeBlock.tierLabel}</span>
            </div>

            {/* Quick Stand Switcher Pills */}
            <div className="stand-mini-tabs">
              {TIER_RINGS.map((t) => {
                const candidate = standBlocks.find(
                  (b) => b.direction === activeBlock.direction && b.tier === t.key
                );
                if (!candidate) return null;
                return (
                  <button
                    key={t.key}
                    type="button"
                    className={`domain-pill ${activeBlock.tier === t.key ? "active" : ""}`}
                    onClick={() => setActiveBlockId(candidate.id)}
                  >
                    {t.title} ({formatINR(candidate.pricePaise)})
                  </button>
                );
              })}
            </div>

            <div className="stand-mini-tabs">
              {DIRECTIONS.map((d) => {
                const candidate = standBlocks.find(
                  (b) => b.direction === d.key && b.tier === activeBlock.tier
                );
                if (!candidate) return null;
                return (
                  <button
                    key={d.key}
                    type="button"
                    className={`domain-pill ${activeBlock.direction === d.key ? "active" : ""}`}
                    onClick={() => setActiveBlockId(candidate.id)}
                  >
                    {d.title}
                    <span className="domain-count">{candidate.availableCount}</span>
                  </button>
                );
              })}
            </div>

            <div className="stand-pitch-bar">
              {arenaKind === "concert"
                ? "↑ Main Stage Sightline"
                : "↑ Center Pitch / Field View"}
            </div>

            <div className="stand-rows-box">
              {activeBlock.rows.map(({ rowLabel, seats: rowSeats }) => (
                <div key={rowLabel} className="stand-seat-row">
                  <span className="stand-row-label">Row {rowLabel}</span>
                  <div className="stand-row-seats">
                    {rowSeats.map((seat) => {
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

                      return (
                        <button
                          key={seat.id}
                          type="button"
                          disabled={unclickable}
                          className={`seat-btn tier-${seat.tier} ${stateClass}`}
                          onClick={() => onToggleSeat(seat)}
                          onMouseEnter={() => onPreviewSeat?.(seat)}
                          onMouseLeave={() => onPreviewSeat?.(null)}
                          onFocus={() => onPreviewSeat?.(seat)}
                          onBlur={() => onPreviewSeat?.(null)}
                          title={`${activeBlock.label} · Seat ${seat.label} · ${formatINR(
                            seat.price_paise
                          )}`}
                        >
                          <span>{seat.label}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
