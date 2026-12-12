import { ArrowLeft, ArrowRight, Film, MapPin, Mic2, Music2, Sparkles, Trophy } from "lucide-react";
import { formatINR } from "../api";
import type { ShowDomain, ShowSummary } from "../types";
import type { DomainFilter } from "./ShowSelector";
import { DiscoveryHub } from "./DiscoveryHub";

interface DomainLandingProps {
  allShows: ShowSummary[];
  activeCity: string;
  onSelectDomain: (domain: DomainFilter) => void;
  onBackToCity: () => void;
  onSelectShow: (showId: number) => void;
}

const DOMAINS: {
  id: ShowDomain;
  title: string;
  subtitle: string;
  icon: typeof Film;
  iconColor: string;
  pillClass: string;
}[] = [
  {
    id: "MOVIES",
    title: "Movies",
    subtitle: "IMAX 3D, 4DX, Dolby Atmos & latest theatrical releases",
    icon: Film,
    iconColor: "#2563eb",
    pillClass: "pill-blue",
  },
  {
    id: "CONCERTS",
    title: "Concerts",
    subtitle: "Stadium tours, music festivals & live artist performances",
    icon: Music2,
    iconColor: "#e11d48",
    pillClass: "pill-rose",
  },
  {
    id: "SPORTS",
    title: "Sports",
    subtitle: "Cricket T20 clashes, football derbies, kabaddi & marathons",
    icon: Trophy,
    iconColor: "#059669",
    pillClass: "pill-emerald",
  },
  {
    id: "COMEDY",
    title: "Comedy & Theatre",
    subtitle: "Stand-up specials, candlelit symphonies & stage plays",
    icon: Mic2,
    iconColor: "#d97706",
    pillClass: "pill-amber",
  },
];

export function DomainLanding({
  allShows,
  activeCity,
  onSelectDomain,
  onBackToCity,
  onSelectShow,
}: DomainLandingProps) {
  const cityLabel = activeCity === "ALL" ? "All India" : activeCity;
  const cityScopedShows =
    activeCity === "ALL" ? allShows : allShows.filter((s) => s.city === activeCity);
  const totalUniqueInCity = new Set(
    cityScopedShows.map((s) => `${s.domain}::${s.title}::${s.city}`)
  ).size;

  return (
    <section aria-label="Choose entertainment category">
      <div className="subpage-header">
        <button type="button" className="back-btn" onClick={onBackToCity}>
          <ArrowLeft size={14} /> Change City
        </button>
      </div>

      <DiscoveryHub shows={cityScopedShows} cityLabel={cityLabel} onSelectShow={onSelectShow} />

      <div className="city-landing-top" style={{ marginTop: 26 }}>
        <div className="landing-intro" style={{ margin: 0 }}>
          <h2>Browse by category in {cityLabel}</h2>
          <p>
            Pick an entertainment category to explore dates, theaters, and live showtimes in{" "}
            {cityLabel}.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => onSelectDomain("ALL")}
        >
          <Sparkles size={13} color="var(--brand)" /> View All Categories ({totalUniqueInCity})
        </button>
      </div>

      <div className="domains-landing-grid" style={{ marginTop: 18 }}>
        {DOMAINS.map((dom) => {
          const Icon = dom.icon;
          const domainShows = cityScopedShows.filter((s) => s.domain === dom.id);
          const uniqueShows = new Set(domainShows.map((s) => `${s.title}::${s.city}`)).size;
          const venues = Array.from(new Set(domainShows.map((s) => s.venue)));
          const minPrice = domainShows.reduce(
            (min, s) => (s.min_price_paise < min ? s.min_price_paise : min),
            domainShows[0]?.min_price_paise ?? 0
          );

          const venuePreview =
            venues.length === 0
              ? `No shows listed in ${cityLabel}`
              : venues.length <= 2
              ? venues.join(", ")
              : `${venues.slice(0, 2).join(", ")} +${venues.length - 2} more`;

          return (
            <button
              key={dom.id}
              type="button"
              className={`domain-hero-card domain-${dom.id}`}
              onClick={() => onSelectDomain(dom.id)}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div className="domain-icon-box">
                  <Icon size={22} color={dom.iconColor} />
                </div>
                <span className={`pill ${dom.pillClass}`}>
                  {uniqueShows} {uniqueShows === 1 ? "Show" : "Shows"}
                </span>
              </div>

              <div>
                <h3 style={{ margin: "0 0 4px", fontSize: 19, fontWeight: 800 }}>{dom.title}</h3>
                <p style={{ margin: 0, fontSize: 13, color: "var(--ink-secondary)" }}>
                  {dom.subtitle}
                </p>
              </div>

              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  paddingTop: 10,
                  borderTop: "1px solid var(--border-light)",
                  fontSize: 12.5,
                  gap: 8,
                  flexWrap: "wrap",
                }}
              >
                <span style={{ color: "var(--ink-secondary)" }}>
                  <MapPin size={12} style={{ verticalAlign: "-2px", marginRight: 4 }} />
                  {venuePreview}
                </span>
                <span
                  style={{
                    fontWeight: 700,
                    color: "var(--ink-primary)",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 4,
                  }}
                >
                  {minPrice > 0 ? `From ${formatINR(minPrice)}` : "Browse"}{" "}
                  <ArrowRight size={14} />
                </span>
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
