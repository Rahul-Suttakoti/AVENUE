import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Flame, MapPin, Moon, CalendarDays, Wallet } from "lucide-react";
import { formatINR } from "../api";
import type { ShowSummary } from "../types";
import { ShowPoster } from "./ShowPoster";

interface DiscoveryHubProps {
  shows: ShowSummary[]; // already scoped to the active city and category
  cityLabel: string;
  onSelectShow: (showId: number) => void;
}

interface Experience {
  primary: ShowSummary; // earliest upcoming showtime
  minPrice: number;
  sold: number;
  total: number;
  venues: number;
  hasTonight: boolean;
  hasWeekend: boolean;
}

const DOMAIN_LABEL: Record<string, string> = {
  MOVIES: "Movie",
  CONCERTS: "Concert",
  SPORTS: "Sports",
  COMEDY: "Comedy & Theatre",
};

function whenLabel(iso: string): string {
  const dt = new Date(iso);
  const now = new Date();
  const time = dt.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
  const sameDay = dt.toDateString() === now.toDateString();
  const tmrw = new Date(now);
  tmrw.setDate(now.getDate() + 1);
  if (sameDay) return `Today · ${time}`;
  if (dt.toDateString() === tmrw.toDateString()) return `Tomorrow · ${time}`;
  return `${dt.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" })} · ${time}`;
}

function isThisWeekend(dt: Date, now: Date): boolean {
  const day = now.getDay(); // 0 Sun ... 6 Sat
  const daysToSat = (6 - day + 7) % 7;
  const sat = new Date(now);
  sat.setDate(now.getDate() + (day === 0 ? -1 : daysToSat));
  sat.setHours(0, 0, 0, 0);
  const monEnd = new Date(sat);
  monEnd.setDate(sat.getDate() + 2);
  return dt >= sat && dt < monEnd;
}

function groupExperiences(shows: ShowSummary[]): Experience[] {
  const now = new Date();
  const map = new Map<string, Experience>();
  const venueSets = new Map<string, Set<string>>();
  for (const s of shows) {
    const start = new Date(s.starts_at);
    if (start.getTime() < now.getTime()) continue;
    const key = `${s.domain}::${s.title}::${s.city}`;
    const tonight = start.toDateString() === now.toDateString();
    const weekend = isThisWeekend(start, now);
    const e = map.get(key);
    if (!e) {
      map.set(key, {
        primary: s,
        minPrice: s.min_price_paise,
        sold: s.booked_count + s.held_count,
        total: s.total_count,
        venues: 1,
        hasTonight: tonight,
        hasWeekend: weekend,
      });
      venueSets.set(key, new Set([s.venue]));
    } else {
      if (s.starts_at < e.primary.starts_at) e.primary = s;
      e.minPrice = Math.min(e.minPrice, s.min_price_paise);
      e.sold += s.booked_count + s.held_count;
      e.total += s.total_count;
      e.hasTonight ||= tonight;
      e.hasWeekend ||= weekend;
      const vs = venueSets.get(key)!;
      vs.add(s.venue);
      e.venues = vs.size;
    }
  }
  return Array.from(map.values());
}

function fillRatio(e: Experience): number {
  return e.total > 0 ? e.sold / e.total : 0;
}

function PosterCard({ exp, onSelect }: { exp: Experience; onSelect: () => void }) {
  const s = exp.primary;
  const pct = Math.round(fillRatio(exp) * 100);
  return (
    <button type="button" className="rail-card" onClick={onSelect}>
      <div className={`rail-poster domain-${s.domain}`}>
        <ShowPoster title={s.title} domain={s.domain} />
        <span className="rail-chip">{DOMAIN_LABEL[s.domain] ?? s.category}</span>
        {pct >= 40 && (
          <span className="rail-chip rail-chip-hot">
            <Flame size={11} /> {pct}% gone
          </span>
        )}
      </div>
      <div className="rail-body">
        <div className="rail-title">{s.title}</div>
        <div className="rail-when">{whenLabel(s.starts_at)}</div>
        <div className="rail-venue">
          <MapPin size={11} /> {exp.venues > 1 ? `${exp.venues} venues` : s.venue}
        </div>
        <div className="rail-price">From {formatINR(exp.minPrice)}</div>
      </div>
    </button>
  );
}

// A row with one or two posters looks broken, so it is left out.
const MIN_RAIL_ITEMS = 3;

function Rail({
  title,
  icon,
  items,
  onSelectShow,
}: {
  title: string;
  icon: JSX.Element;
  items: Experience[];
  onSelectShow: (id: number) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  if (items.length < MIN_RAIL_ITEMS) return null;
  const scroll = (dir: number) => {
    const el = ref.current;
    if (el) el.scrollBy({ left: dir * el.clientWidth * 0.85, behavior: "smooth" });
  };
  return (
    <section className="rail">
      <div className="rail-head">
        <h3>
          {icon} {title}
        </h3>
        <div className="rail-arrows">
          <button type="button" aria-label={`Scroll ${title} left`} onClick={() => scroll(-1)}>
            <ChevronLeft size={16} />
          </button>
          <button type="button" aria-label={`Scroll ${title} right`} onClick={() => scroll(1)}>
            <ChevronRight size={16} />
          </button>
        </div>
      </div>
      <div className="rail-track" ref={ref}>
        {items.map((exp) => (
          <PosterCard
            key={`${exp.primary.domain}-${exp.primary.title}-${exp.primary.city}`}
            exp={exp}
            onSelect={() => onSelectShow(exp.primary.id)}
          />
        ))}
      </div>
    </section>
  );
}

export function DiscoveryHub({ shows, cityLabel, onSelectShow }: DiscoveryHubProps) {
  const experiences = useMemo(() => groupExperiences(shows), [shows]);

  const heroItems = useMemo(
    () =>
      [...experiences]
        .sort((a, b) => fillRatio(b) - fillRatio(a) || a.primary.starts_at.localeCompare(b.primary.starts_at))
        .slice(0, 5),
    [experiences]
  );
  const sellingFast = useMemo(
    () => [...experiences].sort((a, b) => fillRatio(b) - fillRatio(a)).slice(5, 21),
    [experiences]
  );
  const tonight = useMemo(() => experiences.filter((e) => e.hasTonight).slice(0, 16), [experiences]);
  const weekend = useMemo(() => experiences.filter((e) => e.hasWeekend).slice(0, 16), [experiences]);
  const budget = useMemo(
    () =>
      experiences
        .filter((e) => e.minPrice <= 50000)
        .sort((a, b) => a.minPrice - b.minPrice)
        .slice(0, 16),
    [experiences]
  );

  const [heroIdx, setHeroIdx] = useState(0);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused || heroItems.length < 2) return;
    const t = window.setInterval(() => setHeroIdx((i) => (i + 1) % heroItems.length), 5500);
    return () => window.clearInterval(t);
  }, [paused, heroItems.length]);
  useEffect(() => {
    if (heroIdx >= heroItems.length) setHeroIdx(0);
  }, [heroItems.length, heroIdx]);

  if (experiences.length === 0) return null;
  const hero = heroItems[Math.min(heroIdx, heroItems.length - 1)];

  return (
    <div className="discovery-hub">
      {hero && (
        <section
          className="hero-carousel"
          aria-roledescription="carousel"
          aria-label={`Top picks in ${cityLabel}`}
          onMouseEnter={() => setPaused(true)}
          onMouseLeave={() => setPaused(false)}
        >
          <div className={`hero-slide domain-${hero.primary.domain}`} key={hero.primary.id}>
            <div className="hero-poster">
              <ShowPoster title={hero.primary.title} domain={hero.primary.domain} wide />
            </div>
            <div className="hero-content">
              <span className="hero-kicker">
                <Flame size={13} /> Top pick in {cityLabel}
              </span>
              <h2 className="hero-title">{hero.primary.title}</h2>
              <div className="hero-meta">
                {DOMAIN_LABEL[hero.primary.domain]} · {hero.primary.category} · {whenLabel(hero.primary.starts_at)}
              </div>
              <div className="hero-meta">
                <MapPin size={13} /> {hero.venues > 1 ? `${hero.venues} venues` : hero.primary.venue}
              </div>
              <div className="hero-cta-row">
                <button type="button" className="btn btn-primary" onClick={() => onSelectShow(hero.primary.id)}>
                  Book now · from {formatINR(hero.minPrice)}
                </button>
                {Math.round(fillRatio(hero) * 100) >= 1 && (
                  <span className="hero-fill">{Math.round(fillRatio(hero) * 100)}% of seats taken</span>
                )}
              </div>
            </div>
          </div>
          {heroItems.length > 1 && (
            <>
              <button
                type="button"
                className="hero-nav hero-prev"
                aria-label="Previous pick"
                onClick={() => setHeroIdx((i) => (i - 1 + heroItems.length) % heroItems.length)}
              >
                <ChevronLeft size={18} />
              </button>
              <button
                type="button"
                className="hero-nav hero-next"
                aria-label="Next pick"
                onClick={() => setHeroIdx((i) => (i + 1) % heroItems.length)}
              >
                <ChevronRight size={18} />
              </button>
              <div className="hero-dots">
                {heroItems.map((h, i) => (
                  <button
                    key={h.primary.id}
                    type="button"
                    aria-label={`Show pick ${i + 1}`}
                    className={i === heroIdx ? "active" : ""}
                    onClick={() => setHeroIdx(i)}
                  />
                ))}
              </div>
            </>
          )}
        </section>
      )}

      <Rail
        title={sellingFast.slice(0, MIN_RAIL_ITEMS).every((e) => e.sold > 0) ? "Selling fast" : "More picks"}
        icon={<Flame size={16} />}
        items={sellingFast}
        onSelectShow={onSelectShow} />
      <Rail title="Happening today" icon={<Moon size={16} />} items={tonight} onSelectShow={onSelectShow} />
      <Rail title="This weekend" icon={<CalendarDays size={16} />} items={weekend} onSelectShow={onSelectShow} />
      <Rail title="Under ₹500" icon={<Wallet size={16} />} items={budget} onSelectShow={onSelectShow} />
    </div>
  );
}
