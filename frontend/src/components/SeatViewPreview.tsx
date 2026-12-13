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
/* A small pinhole-camera projection: everything is placed in metres in a
   simple venue model and projected from the seat's eye position, so size,
   angle and height of view all follow from where the seat really is. */

const VB_W = 640;
const VB_H = 300;

interface Cam {
  x: number;
  y: number;
  f: number;
  horizon: number;
  cx?: number; // where "straight ahead" lands in the picture; moves when you turn to look
}

function proj(c: Cam, X: number, Y: number, Z: number): [number, number] {
  const z = Math.max(0.2, Z);
  return [(c.cx ?? VB_W / 2) + (c.f * (X - c.x)) / z, c.horizon - (c.f * (Y - c.y)) / z];
}

function poly(c: Cam, pts: [number, number, number][]): string {
  return pts.map(([X, Y, Z]) => proj(c, X, Y, Z).map((v) => v.toFixed(1)).join(",")).join(" ");
}

// Deterministic pseudo-random so the crowd doesn't flicker between renders.
function rand(a: number, b: number): number {
  const v = Math.sin(a * 127.1 + b * 311.7) * 43758.5453;
  return v - Math.floor(v);
}

function seatRows(c: Cam, rows: number, floorAt: (j: number) => number, halfW: number, standing: boolean) {
  const out: JSX.Element[] = [];
  for (let j = Math.min(rows, 9); j >= 1; j--) {
    const Z = j * 0.95;
    const fy = floorAt(j);
    const fade = Math.min(1, 0.45 + j * 0.06);
    for (let X = -halfW + 0.3; X <= halfW - 0.3; X += 0.56) {
      const occupied = rand(j, X) > (standing ? 0.15 : 0.35);
      if (!standing) {
        const backTop = fy + 1.0;
        const [x1, y1] = proj(c, X - 0.24, backTop, Z + 0.1);
        const [x2, y2] = proj(c, X + 0.24, fy + 0.35, Z + 0.1);
        out.push(
          <rect
            key={`b${j}-${X.toFixed(2)}`}
            x={x1}
            y={y1}
            width={Math.max(1, x2 - x1)}
            height={Math.max(1, y2 - y1)}
            rx={(x2 - x1) * 0.25}
            fill="url(#svpSeat)"
            opacity={fade}
          />
        );
      }
      if (occupied) {
        const headY = fy + (standing ? 1.62 : 1.18) + (rand(X, j) - 0.5) * 0.12;
        const hx = X + (rand(j * 3, X) - 0.5) * 0.12;
        const [cx, cy] = proj(c, hx, headY, Z);
        const [, cy2] = proj(c, hx, headY - 0.11, Z);
        const r = Math.max(0.8, Math.abs(cy2 - cy));
        const shade = 14 + j * 3;
        out.push(
          <g key={`h${j}-${X.toFixed(2)}`} fill={`rgb(${shade},${shade - 2},${shade + 4})`}>
            <ellipse cx={cx} cy={cy + r * 2.3} rx={r * 2.1} ry={r * 1.3} />
            <circle cx={cx} cy={cy} r={r} />
          </g>
        );
        if (standing && rand(X * 7, j) > 0.86) {
          const [ax, ay] = proj(c, hx + 0.18, headY + 0.45, Z);
          out.push(
            <g key={`a${j}-${X.toFixed(2)}`}>
              <line x1={cx + r} y1={cy + r} x2={ax} y2={ay} stroke={`rgb(${shade},${shade},${shade + 4})`} strokeWidth={r * 0.7} strokeLinecap="round" />
              <circle cx={ax} cy={ay - r * 0.4} r={Math.max(0.8, r * 0.45)} fill="#fffbe6" />
              <circle cx={ax} cy={ay - r * 0.4} r={r * 2} fill="url(#svpGlowWarm)" opacity={0.6} />
            </g>
          );
        }
      }
    }
  }
  return out;
}

function CinemaView({ g, title }: { g: ViewGeometry; title: string }) {
  const halfW = 8;
  const Zs = 4.5 + g.depth * 15;
  const rise = 0.32;
  const myFloor = Math.max(0, (g.rowsAhead + 1) * rise);
  const floorAt = (j: number) => Math.max(0, myFloor - j * rise);
  const sw = 6.6;
  const sb = 1.6;
  const sh = sw * 0.42;
  // From close or sideways seats you turn your head, so keep the screen in the picture.
  const eyeX = g.lateral * (halfW - 1.5);
  const eyeY = myFloor + 1.15;
  const f = Math.min(300, (540 * Zs) / (2 * sw));
  const c: Cam = {
    x: eyeX,
    y: eyeY,
    f,
    horizon: Math.max(150, 16 + (f * (sb + sh * 2 - eyeY)) / Zs),
    cx: VB_W / 2 + (0.8 * f * eyeX) / Zs,
  };
  const screen = poly(c, [
    [-sw, sb + sh * 2, Zs],
    [sw, sb + sh * 2, Zs],
    [sw, sb, Zs],
    [-sw, sb, Zs],
  ]);
  const [scx, scy] = proj(c, 0, sb + sh, Zs);
  const [sxl] = proj(c, -sw, 0, Zs);
  const [sxr] = proj(c, sw, 0, Zs);
  const sWidth = sxr - sxl;
  const lights: JSX.Element[] = [];
  for (let z = 1.5; z < Zs - 0.5; z += 2.2) {
    for (const side of [-1, 1]) {
      const [lx, ly] = proj(c, side * (halfW - 0.05), 3.2, z);
      const rr = Math.max(0.8, 10 / z);
      lights.push(
        <g key={`${side}-${z}`}>
          <circle cx={lx} cy={ly} r={rr * 3} fill="url(#svpGlowWarm)" opacity={0.55} />
          <circle cx={lx} cy={ly} r={rr * 0.6} fill="#ffd9a0" />
        </g>
      );
    }
  }
  return (
    <g>
      <polygon points={poly(c, [[-halfW, 9, 0.3], [halfW, 9, 0.3], [halfW, 9, Zs], [-halfW, 9, Zs]])} fill="#0b0a0f" />
      <polygon points={poly(c, [[-halfW, 0, 0.3], [-halfW, 9, 0.3], [-halfW, 9, Zs], [-halfW, 0, Zs]])} fill="url(#svpWallL)" />
      <polygon points={poly(c, [[halfW, 0, 0.3], [halfW, 9, 0.3], [halfW, 9, Zs], [halfW, 0, Zs]])} fill="url(#svpWallR)" />
      <polygon points={poly(c, [[-halfW, 9, Zs], [halfW, 9, Zs], [halfW, 0, Zs], [-halfW, 0, Zs]])} fill="#120f18" />
      <polygon points={poly(c, [[-halfW, floorAt(0), 0.3], [halfW, floorAt(0), 0.3], [halfW, 0, Zs], [-halfW, 0, Zs]])} fill="#100c10" />
      <ellipse cx={scx} cy={scy + sWidth * 0.18} rx={sWidth * 0.9} ry={sWidth * 0.45} fill="url(#svpSpill)" />
      {lights}
      <polygon points={poly(c, [[-sw - 0.9, 0, Zs - 0.05], [-sw, 0, Zs - 0.05], [-sw, 8.5, Zs - 0.05], [-sw - 0.9, 8.5, Zs - 0.05]])} fill="#3a0d12" />
      <polygon points={poly(c, [[sw, 0, Zs - 0.05], [sw + 0.9, 0, Zs - 0.05], [sw + 0.9, 8.5, Zs - 0.05], [sw, 8.5, Zs - 0.05]])} fill="#3a0d12" />
      <clipPath id="svpScreenClip">
        <polygon points={screen} />
      </clipPath>
      <g clipPath="url(#svpScreenClip)">
        <rect x={sxl - 40} y={scy - sWidth} width={sWidth + 80} height={sWidth * 2} fill="url(#svpFilmSky)" />
        <circle cx={scx + sWidth * 0.18} cy={scy + sWidth * 0.02} r={sWidth * 0.06} fill="#ffe7b0" opacity={0.95} />
        <path
          d={`M ${sxl - 40} ${scy + sWidth * 0.09} Q ${scx - sWidth * 0.25} ${scy - sWidth * 0.02} ${scx - sWidth * 0.05} ${scy + sWidth * 0.07} T ${sxr + 40} ${scy + sWidth * 0.04} L ${sxr + 40} ${scy + sWidth} L ${sxl - 40} ${scy + sWidth} Z`}
          fill="#1c1420"
        />
        <path
          d={`M ${sxl - 40} ${scy + sWidth * 0.14} Q ${scx} ${scy + sWidth * 0.06} ${sxr + 40} ${scy + sWidth * 0.13} L ${sxr + 40} ${scy + sWidth} L ${sxl - 40} ${scy + sWidth} Z`}
          fill="#0d0a10"
        />
        <text x={scx} y={scy + sWidth * 0.2} textAnchor="middle" fontSize={Math.max(6, sWidth / 16)} fontWeight={600} fill="#fff" opacity={0.75} letterSpacing={3}>
          {title.toUpperCase().slice(0, 26)}
        </text>
      </g>
      <polygon points={screen} fill="none" stroke="#ffffff" strokeOpacity={0.08} />
      {[-1, 1].map((side) => {
        const [ex, ey] = proj(c, side * (halfW - 0.6), 2.6, Zs - 0.1);
        const s = Math.max(2, 60 / Zs);
        return <rect key={side} x={ex - s} y={ey - s * 0.4} width={s * 2} height={s * 0.8} rx={1} fill="#22c55e" opacity={0.85} />;
      })}
      {seatRows(c, g.rowsAhead, floorAt, halfW - 0.4, false)}
    </g>
  );
}

function StageView({ g }: { g: ViewGeometry }) {
  const halfW = 11;
  const Zs = 4 + g.depth * 22;
  const tiered = g.rowsAhead > 6;
  const rise = tiered ? 0.22 : 0;
  const myFloor = g.rowsAhead * rise;
  const eyeX = g.lateral * (halfW - 2);
  const c: Cam = {
    x: eyeX,
    y: myFloor + (tiered ? 1.15 : 1.6),
    f: 280,
    horizon: 190 - 40 * g.depth,
    cx: VB_W / 2 + (0.75 * 280 * eyeX) / (Zs + 2),
  };
  const floorAt = (j: number) => Math.max(0, myFloor - j * rise);
  const deckH = 1.3;
  const stageW = 7.5;
  const stageD = 6;
  const beams: JSX.Element[] = [];
  [-5, -2.5, 0, 2.5, 5].forEach((bx, i) => {
    const [tx, ty] = proj(c, bx, 9, Zs + 2);
    const tgt = bx + (i % 2 === 0 ? 2.5 : -2.5);
    const [ax, ay] = proj(c, tgt - 1.2, deckH, Zs + 1);
    const [bx2, by] = proj(c, tgt + 1.2, deckH, Zs + 1);
    beams.push(
      <polygon key={i} points={`${tx},${ty} ${ax},${ay} ${bx2},${by}`} fill={i % 2 ? "url(#svpBeamRed)" : "url(#svpBeam)"} opacity={0.55} />
    );
  });
  const performers = [-2.2, 0, 2.4].map((px, i) => {
    const [x, yFoot] = proj(c, px, deckH, Zs + 2.5);
    const [, yHead] = proj(c, px, deckH + 1.75, Zs + 2.5);
    const h = yFoot - yHead;
    return (
      <g key={i} fill="#08070b">
        <circle cx={x} cy={yHead + h * 0.1} r={h * 0.1} />
        <path d={`M ${x - h * 0.16} ${yFoot} L ${x - h * 0.13} ${yHead + h * 0.25} Q ${x} ${yHead + h * 0.18} ${x + h * 0.13} ${yHead + h * 0.25} L ${x + h * 0.16} ${yFoot} Z`} />
      </g>
    );
  });
  return (
    <g>
      <polygon points={poly(c, [[-halfW, 0, 0.3], [-halfW, 12, 0.3], [-halfW, 12, Zs + stageD], [-halfW, 0, Zs + stageD]])} fill="url(#svpWallL)" />
      <polygon points={poly(c, [[halfW, 0, 0.3], [halfW, 12, 0.3], [halfW, 12, Zs + stageD], [halfW, 0, Zs + stageD]])} fill="url(#svpWallR)" />
      <polygon points={poly(c, [[-halfW, floorAt(0), 0.3], [halfW, floorAt(0), 0.3], [halfW, 0, Zs], [-halfW, 0, Zs]])} fill="#0e0b10" />
      <polygon points={poly(c, [[-stageW, deckH + 0.5, Zs + stageD], [stageW, deckH + 0.5, Zs + stageD], [stageW, 8, Zs + stageD], [-stageW, 8, Zs + stageD]])} fill="url(#svpLed)" />
      <polygon points={poly(c, [[-stageW - 1, 9, Zs + 1], [stageW + 1, 9, Zs + 1], [stageW + 1, 9.4, Zs + 1], [-stageW - 1, 9.4, Zs + 1]])} fill="#2a2730" />
      {beams}
      <polygon points={poly(c, [[-stageW, deckH, Zs], [stageW, deckH, Zs], [stageW, deckH, Zs + stageD], [-stageW, deckH, Zs + stageD]])} fill="#1d1820" />
      <polygon points={poly(c, [[-stageW, 0, Zs], [stageW, 0, Zs], [stageW, deckH, Zs], [-stageW, deckH, Zs]])} fill="#0a080c" />
      {performers}
      <rect x={0} y={60} width={VB_W} height={160} fill="url(#svpHaze)" />
      {seatRows(c, g.rowsAhead, floorAt, halfW - 0.5, !tiered)}
    </g>
  );
}

function StadiumView({ g }: { g: ViewGeometry }) {
  const eye = 4 + g.depth * 26;
  const back = 6 + g.depth * 34;
  const fieldL = g.endOn ? 68 : 105;
  const fieldD = g.endOn ? 105 : 68;
  const c: Cam = { x: g.lateral * fieldL * 0.35, y: eye, f: 300, horizon: 70 };
  const Z0 = back;
  const stripes: JSX.Element[] = [];
  const n = 12;
  for (let i = 0; i < n; i++) {
    const z1 = Z0 + (fieldD * i) / n;
    const z2 = Z0 + (fieldD * (i + 1)) / n;
    stripes.push(
      <polygon
        key={i}
        points={poly(c, [[-fieldL / 2, 0, z1], [fieldL / 2, 0, z1], [fieldL / 2, 0, z2], [-fieldL / 2, 0, z2]])}
        fill={i % 2 ? "#2f7d3b" : "#37904a"}
      />
    );
  }
  const line = "#eaf7ea";
  const mid = Z0 + fieldD / 2;
  const circle: [number, number, number][] = [];
  for (let k = 0; k <= 32; k++) {
    const a = (k / 32) * Math.PI * 2;
    circle.push([Math.cos(a) * 9.15, 0, mid + Math.sin(a) * 9.15]);
  }
  const halfway: [number, number, number][] = g.endOn
    ? [[-fieldL / 2, 0, mid], [fieldL / 2, 0, mid]]
    : [[0, 0, Z0], [0, 0, Z0 + fieldD]];
  const [h1, h2] = halfway.map(([X, Y, Z]) => proj(c, X, Y, Z));
  const farZ = Z0 + fieldD + 8;
  const crowd: JSX.Element[] = [];
  for (let r = 0; r < 14; r++) {
    for (let k = 0; k < 70; k++) {
      const X = -fieldL / 2 - 15 + (k / 69) * (fieldL + 30);
      const Z = farZ + r * 1.2;
      const Y = 1 + r * 1.1;
      const [px, py] = proj(c, X + (rand(r, k) - 0.5), Y, Z);
      crowd.push(
        <rect key={`${r}-${k}`} x={px} y={py} width={1.6} height={1.6} fill={["#d9d4cc", "#e0362c", "#2c2c34", "#f3c969", "#7a8aa0"][Math.floor(rand(k, r) * 5)]} opacity={0.75} />
      );
    }
  }
  const towers = [-1, 1].map((side) => {
    const X = side * (fieldL / 2 + 18);
    const [bx, by] = proj(c, X, 0, farZ + 6);
    const [tx, ty] = proj(c, X, 45, farZ + 6);
    return (
      <g key={side}>
        <line x1={bx} y1={by} x2={tx} y2={ty} stroke="#3a3a44" strokeWidth={2} />
        <rect x={tx - 8} y={ty - 5} width={16} height={6} fill="#fffbe8" />
        <circle cx={tx} cy={ty} r={40} fill="url(#svpGlowCool)" />
      </g>
    );
  });
  return (
    <g>
      <rect x={0} y={0} width={VB_W} height={VB_H} fill="url(#svpNight)" />
      {towers}
      <polygon
        points={poly(c, [[-fieldL / 2 - 15, 1, farZ], [fieldL / 2 + 15, 1, farZ], [fieldL / 2 + 15, 17, farZ + 16], [-fieldL / 2 - 15, 17, farZ + 16]])}
        fill="#1a1b22"
      />
      {crowd}
      <polygon
        points={poly(c, [[-fieldL / 2 - 8, 0, Z0 - 4], [fieldL / 2 + 8, 0, Z0 - 4], [fieldL / 2 + 8, 0, farZ], [-fieldL / 2 - 8, 0, farZ]])}
        fill="#285f31"
      />
      {stripes}
      <polygon
        points={poly(c, [[-fieldL / 2, 0, Z0], [fieldL / 2, 0, Z0], [fieldL / 2, 0, Z0 + fieldD], [-fieldL / 2, 0, Z0 + fieldD]])}
        fill="none"
        stroke={line}
        strokeOpacity={0.8}
        strokeWidth={1.2}
      />
      <line x1={h1[0]} y1={h1[1]} x2={h2[0]} y2={h2[1]} stroke={line} strokeOpacity={0.8} strokeWidth={1.2} />
      <polygon points={poly(c, circle)} fill="none" stroke={line} strokeOpacity={0.8} strokeWidth={1.2} />
      <polygon
        points={poly(c, [[-fieldL / 2 - 6, 0, farZ - 2], [fieldL / 2 + 6, 0, farZ - 2], [fieldL / 2 + 6, 1, farZ - 2], [-fieldL / 2 - 6, 1, farZ - 2]])}
        fill="#e0362c"
        opacity={0.85}
      />
      <rect x={0} y={VB_H - 22} width={VB_W} height={4} fill="#55545c" />
      <rect x={0} y={VB_H - 18} width={VB_W} height={18} fill="#16151b" />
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
          <linearGradient id="svpWallL" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="#141019" />
            <stop offset="100%" stopColor="#2a1d2a" />
          </linearGradient>
          <linearGradient id="svpWallR" x1="1" y1="0" x2="0" y2="0">
            <stop offset="0%" stopColor="#141019" />
            <stop offset="100%" stopColor="#2a1d2a" />
          </linearGradient>
          <linearGradient id="svpSeat" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#6e1b22" />
            <stop offset="100%" stopColor="#2a0a0e" />
          </linearGradient>
          <radialGradient id="svpSpill">
            <stop offset="0%" stopColor="#ffd7a8" stopOpacity={0.16} />
            <stop offset="100%" stopColor="#ffd7a8" stopOpacity={0} />
          </radialGradient>
          <radialGradient id="svpGlowWarm">
            <stop offset="0%" stopColor="#ffcf8a" stopOpacity={0.7} />
            <stop offset="100%" stopColor="#ffcf8a" stopOpacity={0} />
          </radialGradient>
          <radialGradient id="svpGlowCool">
            <stop offset="0%" stopColor="#f4f7ff" stopOpacity={0.55} />
            <stop offset="100%" stopColor="#f4f7ff" stopOpacity={0} />
          </radialGradient>
          <linearGradient id="svpFilmSky" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#1b2a4a" />
            <stop offset="38%" stopColor="#5b4a7a" />
            <stop offset="47%" stopColor="#e0866a" />
            <stop offset="52%" stopColor="#f5c58a" />
            <stop offset="100%" stopColor="#f5c58a" />
          </linearGradient>
          <linearGradient id="svpBeam" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#fff3d6" stopOpacity={0.85} />
            <stop offset="100%" stopColor="#fff3d6" stopOpacity={0} />
          </linearGradient>
          <linearGradient id="svpBeamRed" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#ff6b5e" stopOpacity={0.8} />
            <stop offset="100%" stopColor="#ff6b5e" stopOpacity={0} />
          </linearGradient>
          <linearGradient id="svpLed" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#3b0d1a" />
            <stop offset="50%" stopColor="#b3261e" />
            <stop offset="100%" stopColor="#f08a3c" />
          </linearGradient>
          <linearGradient id="svpHaze" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#ffffff" stopOpacity={0} />
            <stop offset="60%" stopColor="#ffffff" stopOpacity={0.05} />
            <stop offset="100%" stopColor="#ffffff" stopOpacity={0} />
          </linearGradient>
          <linearGradient id="svpNight" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#0b1020" />
            <stop offset="100%" stopColor="#1c2236" />
          </linearGradient>
          <radialGradient id="svpVignette">
            <stop offset="60%" stopColor="#000" stopOpacity={0} />
            <stop offset="100%" stopColor="#000" stopOpacity={0.55} />
          </radialGradient>
        </defs>

        <rect x={0} y={0} width={VB_W} height={VB_H} fill="#09080c" />
        {g.mode === "screen" && <CinemaView g={g} title={show.title} />}
        {g.mode === "stage" && <StageView g={g} />}
        {g.mode === "field" && <StadiumView g={g} />}
        <rect x={0} y={0} width={VB_W} height={VB_H} fill="url(#svpVignette)" pointerEvents="none" />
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
