import { useMemo } from "react";
import { Eye } from "lucide-react";
import { formatINR } from "../api";
import type { Seat, ShowSummary } from "../types";

/**
 * "View From Your Seat": a drawn preview of what the stage, screen or field
 * looks like from one specific seat. It is computed from the seat's row
 * depth and its position across the row, so it works for every show
 * without venue photos.
 */

type ViewMode = "screen" | "stage" | "field";

interface SeatViewPreviewProps {
  show: ShowSummary;
  seats: Seat[];
  seat: Seat | null;
  isStadium: boolean;
  isHover: boolean;
}

interface ViewGeometry {
  mode: ViewMode;
  depth: number; // 0 = closest row, 1 = farthest row
  lateral: number; // -1 = far left, 0 = centre, 1 = far right
  rowsAhead: number;
  rowsTotal: number;
  endOn: boolean; // stadium: seated behind the goal / wicket ends
  standName: string | null;
}

const TIER_ORDER: Record<string, number> = { VIP: 0, PREMIUM: 1, STANDARD: 2 };
const STAND_NAMES = ["North Pavilion", "East Stand", "South Pavilion", "West Stand"];

function groupRows(seats: Seat[]): Map<string, Seat[]> {
  const byRow = new Map<string, Seat[]>();
  for (const s of seats) {
    const arr = byRow.get(s.row_label) ?? [];
    arr.push(s);
    byRow.set(s.row_label, arr);
  }
  return byRow;
}

function spread(idx: number, n: number): number {
  return n > 1 ? (idx / (n - 1)) * 2 - 1 : 0;
}

export function computeViewGeometry(
  show: ShowSummary,
  seats: Seat[],
  seat: Seat,
  isStadium: boolean
): ViewGeometry {
  const byRow = groupRows(seats);
  const rowLabels = Array.from(byRow.keys());

  if (!isStadium) {
    const rowIdx = Math.max(0, rowLabels.indexOf(seat.row_label));
    const rowSeats = byRow.get(seat.row_label) ?? [seat];
    const idx = Math.max(0, rowSeats.findIndex((s) => s.id === seat.id));
    return {
      mode: show.domain === "MOVIES" ? "screen" : "stage",
      depth: rowLabels.length > 1 ? rowIdx / (rowLabels.length - 1) : 0,
      lateral: spread(idx, rowSeats.length),
      rowsAhead: rowIdx,
      rowsTotal: rowLabels.length,
      endOn: false,
      standName: null,
    };
  }

  // Stadium: VIP ring is closest to the field, then lower bowl, then upper tier.
  // Each row is split into four stands the same way StadiumBowlMap does it.
  const band = TIER_ORDER[seat.tier] ?? 2;
  const tierRows = rowLabels.filter((r) => {
    const t = byRow.get(r)?.[0]?.tier ?? "STANDARD";
    return (TIER_ORDER[t] ?? 2) === band;
  });
  const lowerRows = rowLabels.filter((r) => {
    const t = byRow.get(r)?.[0]?.tier ?? "STANDARD";
    return (TIER_ORDER[t] ?? 2) < band;
  }).length;
  const rIdx = Math.max(0, tierRows.indexOf(seat.row_label));
  const rowSeats = byRow.get(seat.row_label) ?? [seat];
  const total = rowSeats.length;
  const idx = Math.max(0, rowSeats.findIndex((s) => s.id === seat.id));
  let quarter = 0;
  for (let q = 0; q < 4; q++) {
    const start = Math.floor((q * total) / 4);
    const end = Math.floor(((q + 1) * total) / 4);
    if (idx >= start && idx < end) {
      quarter = q;
      break;
    }
  }
  const qStart = Math.floor((quarter * total) / 4);
  const qEnd = Math.floor(((quarter + 1) * total) / 4);
  const depth = (band + (rIdx + 0.5) / Math.max(1, tierRows.length)) / 3;

  // A stand covers only part of the bowl, so the sideways offset inside it is modest.
  return {
    mode: show.domain === "SPORTS" ? "field" : "stage",
    depth,
    lateral: spread(idx - qStart, qEnd - qStart) * 0.5,
    rowsAhead: lowerRows + rIdx,
    rowsTotal: rowLabels.length,
    endOn: quarter === 0 || quarter === 2,
    standName: STAND_NAMES[quarter],
  };
}

function viewScore(g: ViewGeometry): number {
  const lat = Math.abs(g.lateral);
  let score: number;
  if (g.mode === "screen") {
    // Cinemas: about two-thirds of the way back and centred is the sweet spot.
    score = 100 - 75 * Math.abs(g.depth - 0.65) - 28 * Math.pow(lat, 1.4);
    if (g.depth < 0.15) score -= 10;
  } else if (g.mode === "stage") {
    score = 100 - 42 * g.depth - 28 * Math.pow(lat, 1.3);
  } else {
    score = 100 - 45 * Math.abs(g.depth - 0.4) - 22 * lat - (g.endOn ? 12 : 0);
  }
  return Math.round(Math.min(99, Math.max(25, score)));
}

function scoreLabel(score: number): string {
  if (score >= 85) return "Sweet spot";
  if (score >= 72) return "Great view";
  if (score >= 58) return "Good view";
  return "Budget view";
}

function describe(g: ViewGeometry): { distance: string; angle: string; tip: string } {
  const D = 0.35 + g.depth * 1.6;
  const angleDeg = Math.round((Math.atan((Math.abs(g.lateral) * 0.9) / D) * 180) / Math.PI);
  const side = g.lateral < -0.08 ? "left" : g.lateral > 0.08 ? "right" : "";
  const angle = side ? `${angleDeg}° ${side} of centre` : "Dead centre";
  const target = g.mode === "screen" ? "screen" : g.mode === "stage" ? "stage" : "field";

  let distance: string;
  if (g.mode === "field") {
    distance =
      g.depth < 0.34 ? "Pitch-side ring" : g.depth < 0.67 ? "Lower bowl, mid height" : "Upper tier, high up";
  } else if (g.rowsAhead === 0) {
    distance = `Front row, nothing between you and the ${target}`;
  } else {
    distance = `${g.rowsAhead} ${g.rowsAhead === 1 ? "row" : "rows"} from the ${target}`;
  }

  let tip: string;
  if (g.mode === "screen") {
    const fill = Math.round(((2 * Math.atan(0.8 / D)) * 180) / Math.PI);
    tip =
      g.depth < 0.2
        ? `Very close: the screen fills about ${fill}° of your view, so expect to look up.`
        : g.depth > 0.85
        ? `Screen fills about ${fill}° of your view: relaxed, the whole frame at a glance.`
        : `Screen fills about ${fill}° of your view: immersive without craning your neck.`;
  } else if (g.mode === "stage") {
    tip =
      g.depth < 0.25
        ? "Close enough to see expressions. Sound will be loud here."
        : g.depth > 0.75
        ? "You'll see the whole stage picture. The screens help with faces."
        : "Balanced spot: good sight lines and well-mixed sound.";
  } else {
    tip = g.endOn
      ? "End-on view: great for action at your end, depth is harder to judge at the far end."
      : g.depth > 0.67
      ? "High up: you can read the whole game's shape, players look small."
      : "Side-on view of the whole field, the classic broadcast angle.";
  }
  return { distance, angle, tip };
}

/* ------------------------------ drawing ------------------------------ */

const VB_W = 640;
const VB_H = 280;

function Heads({ g }: { g: ViewGeometry }) {
  const maxRows = g.mode === "field" ? 3 : 5;
  const rows = Math.min(g.rowsAhead, maxRows);
  if (rows <= 0) return null;
  const shift = g.lateral * 26;
  const out: JSX.Element[] = [];
  // Draw the farthest visible row first so nearer heads overlap it.
  for (let j = rows; j >= 1; j--) {
    const scale = 1 / Math.pow(j, 0.75);
    const r = (g.mode === "field" ? 15 : 21) * scale;
    const yBase = VB_H - (j - 1) * (g.mode === "field" ? 14 : 20) + r * 0.6;
    const gap = r * 3.1;
    const offset = (j % 2) * gap * 0.5 + shift * scale;
    const shade = Math.round(10 + j * 7);
    for (let x = -gap + offset; x < VB_W + gap; x += gap) {
      out.push(
        <g key={`${j}-${x.toFixed(1)}`} fill={`rgb(${shade},${shade},${shade + 6})`}>
          <circle cx={x} cy={yBase - r * 1.55} r={r} />
          <ellipse cx={x} cy={yBase + r * 0.5} rx={r * 1.55} ry={r * 1.25} />
        </g>
      );
    }
  }
  return <g opacity={0.96}>{out}</g>;
}

function ScreenTarget({ g, title }: { g: ViewGeometry; title: string }) {
  const D = 1 + g.depth * 2.1;
  const w = (560 / D) * (1 - 0.18 * Math.abs(g.lateral));
  const h = w * 0.42;
  const cx = VB_W / 2 - g.lateral * 150 * (1 - g.depth * 0.35);
  const cy = 62 + h / 2 + (1 - g.depth) * 6;
  // The near edge of the screen looks taller than the far edge.
  const near = 1 + 0.22 * Math.abs(g.lateral);
  const far = 1 - 0.22 * Math.abs(g.lateral);
  const hL = g.lateral < 0 ? h * near : h * far;
  const hR = g.lateral < 0 ? h * far : h * near;
  const x1 = cx - w / 2;
  const x2 = cx + w / 2;
  const pts = `${x1},${cy - hL / 2} ${x2},${cy - hR / 2} ${x2},${cy + hR / 2} ${x1},${cy + hL / 2}`;
  return (
    <g>
      <polygon points={pts} fill="url(#svpScreenGlow)" opacity={0.35} transform={`translate(0 6)`} />
      <polygon points={pts} fill="url(#svpScreen)" stroke="#f8fafc" strokeOpacity={0.35} strokeWidth={1.5} />
      <text
        x={cx}
        y={cy + 4}
        textAnchor="middle"
        fontSize={Math.max(8, w / 18)}
        fontWeight={800}
        fill="#ffffff"
        opacity={0.55}
        letterSpacing={2}
      >
        {title.toUpperCase().slice(0, 28)}
      </text>
    </g>
  );
}

function StageTarget({ g }: { g: ViewGeometry }) {
  const D = 1 + g.depth * 1.9;
  const w = (600 / D) * (1 - 0.15 * Math.abs(g.lateral));
  const cx = VB_W / 2 - g.lateral * 140 * (1 - g.depth * 0.3);
  const top = 70 + g.depth * 18;
  const deckH = 26 / D + 10;
  const backY = top + w * 0.22;
  const skew = g.lateral * 30;
  const performers = [-0.25, 0, 0.25];
  return (
    <g>
      {/* spotlight beams */}
      {[-0.3, 0, 0.3].map((p) => (
        <polygon
          key={p}
          points={`${cx + p * w - 4},0 ${cx + p * w + 4},0 ${cx + p * w * 0.8 + w * 0.12},${backY} ${cx + p * w * 0.8 - w * 0.12},${backY}`}
          fill="url(#svpBeam)"
          opacity={0.55}
        />
      ))}
      {/* backdrop */}
      <rect x={cx - w * 0.42} y={top} width={w * 0.84} height={backY - top} fill="url(#svpStageBack)" rx={4} />
      {/* performers */}
      {performers.map((p) => {
        const px = cx + p * w * 0.6;
        const s = 16 / D + 4;
        return (
          <g key={p} fill="#0b0b12">
            <circle cx={px} cy={backY - s * 2.2} r={s * 0.45} />
            <rect x={px - s * 0.4} y={backY - s * 1.8} width={s * 0.8} height={s * 1.8} rx={s * 0.3} />
          </g>
        );
      })}
      {/* stage deck */}
      <polygon
        points={`${cx - w * 0.48 + skew},${backY} ${cx + w * 0.48 + skew},${backY} ${cx + w * 0.56},${backY + deckH} ${cx - w * 0.56},${backY + deckH}`}
        fill="#2a2140"
        stroke="#fb7185"
        strokeOpacity={0.5}
      />
    </g>
  );
}

function FieldTarget({ g }: { g: ViewGeometry }) {
  // Higher seats look down on more of the field (taller ellipse).
  const elevation = 0.18 + g.depth * 0.32;
  const w = (g.endOn ? 360 : 560) * (1 - g.depth * 0.25);
  const h = w * elevation * (g.endOn ? 1.6 : 1);
  const cx = VB_W / 2 - g.lateral * 90;
  const cy = 70 + h / 2 + (1 - g.depth) * 30;
  const tilt = g.lateral * -6;
  return (
    <g transform={`rotate(${tilt} ${cx} ${cy})`}>
      <ellipse cx={cx} cy={cy} rx={w / 2 + 18} ry={h / 2 + 10} fill="#1f2937" />
      <ellipse cx={cx} cy={cy} rx={w / 2} ry={h / 2} fill="url(#svpGrass)" />
      {/* field markings */}
      <line x1={cx} y1={cy - h / 2} x2={cx} y2={cy + h / 2} stroke="#ecfdf5" strokeOpacity={0.55} />
      <ellipse cx={cx} cy={cy} rx={w * 0.08} ry={h * 0.12} fill="none" stroke="#ecfdf5" strokeOpacity={0.55} />
      <rect
        x={cx - w * 0.04}
        y={cy - h * 0.22}
        width={w * 0.08}
        height={h * 0.44}
        fill="#d6c79a"
        opacity={0.7}
      />
    </g>
  );
}

export function SeatViewPreview({ show, seats, seat, isStadium, isHover }: SeatViewPreviewProps) {
  const g = useMemo(
    () => (seat ? computeViewGeometry(show, seats, seat, isStadium) : null),
    [show, seats, seat, isStadium]
  );

  if (!seat || !g) {
    return (
      <div className="seat-view-card seat-view-empty">
        <Eye size={16} />
        <span>
          <strong>View from your seat:</strong> point at a seat, or select one, to preview what you'll see.
        </span>
      </div>
    );
  }

  const score = viewScore(g);
  const info = describe(g);

  return (
    <div className="seat-view-card" aria-live="polite">
      <div className="seat-view-head">
        <div className="seat-view-title">
          <Eye size={15} />
          <span>
            View from {seat.label}
            {g.standName ? ` · ${g.standName}` : ""}
          </span>
          {isHover && <span className="seat-view-tag">Previewing</span>}
        </div>
        <div className={`seat-view-score ${score >= 85 ? "best" : score >= 72 ? "great" : score >= 58 ? "good" : "budget"}`}>
          <span className="seat-view-score-num">{score}</span>
          <span>{scoreLabel(score)}</span>
        </div>
      </div>

      <svg
        className="seat-view-svg"
        viewBox={`0 0 ${VB_W} ${VB_H}`}
        role="img"
        aria-label={`Drawn view from seat ${seat.label}: ${info.distance}, ${info.angle}.`}
      >
        <defs>
          <linearGradient id="svpRoom" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={g.mode === "field" ? "#0f172a" : "#0a0a12"} />
            <stop offset="100%" stopColor={g.mode === "field" ? "#1e293b" : "#191428"} />
          </linearGradient>
          <linearGradient id="svpScreen" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#fb7185" />
            <stop offset="55%" stopColor="#a855f7" />
            <stop offset="100%" stopColor="#38bdf8" />
          </linearGradient>
          <radialGradient id="svpScreenGlow">
            <stop offset="0%" stopColor="#c084fc" />
            <stop offset="100%" stopColor="#c084fc" stopOpacity={0} />
          </radialGradient>
          <linearGradient id="svpBeam" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#fde68a" stopOpacity={0.9} />
            <stop offset="100%" stopColor="#fde68a" stopOpacity={0} />
          </linearGradient>
          <linearGradient id="svpStageBack" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="#7c3aed" />
            <stop offset="100%" stopColor="#e11d48" />
          </linearGradient>
          <linearGradient id="svpGrass" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#15803d" />
            <stop offset="100%" stopColor="#22c55e" />
          </linearGradient>
        </defs>

        <rect x={0} y={0} width={VB_W} height={VB_H} fill="url(#svpRoom)" />
        {g.mode === "field" &&
          Array.from({ length: 7 }).map((_, i) => (
            <circle key={i} cx={60 + i * 88} cy={18} r={5} fill="#fef9c3" opacity={0.8} />
          ))}
        {g.mode === "screen" && <ScreenTarget g={g} title={show.title} />}
        {g.mode === "stage" && <StageTarget g={g} />}
        {g.mode === "field" && <FieldTarget g={g} />}
        <Heads g={g} />
      </svg>

      <div className="seat-view-facts">
        <span>{info.distance}</span>
        <span>{info.angle}</span>
        <span>{formatINR(seat.price_paise)}</span>
      </div>
      <p className="seat-view-tip">{info.tip}</p>
    </div>
  );
}
