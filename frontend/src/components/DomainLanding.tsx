import type { ReactNode } from "react";
import { ArrowLeft, ArrowRight, Film, MapPin, Mic2, Music2, Sparkles, Trophy } from "lucide-react";
import { formatINR } from "../api";
import type { ShowDomain, ShowSummary } from "../types";
import type { DomainFilter } from "./ShowSelector";

interface DomainLandingProps {
  allShows: ShowSummary[];
  activeCity: string;
  liveBadge: ReactNode;
  onSelectDomain: (domain: DomainFilter) => void;
  onBackToCity: () => void;
}

const DOMAINS: {
  id: ShowDomain;
  title: string;
  subtitle: string;
  icon: typeof Film;
  iconColor: string;
}[] = [
  {
    id: "MOVIES",
    title: "Movies",
    subtitle: "Latest releases, IMAX to local screens",
    icon: Film,
    iconColor: "#2563eb",
  },
  {
    id: "CONCERTS",
    title: "Concerts",
    subtitle: "Live music, gigs, parties & nightlife",
    icon: Music2,
    iconColor: "#e11d48",
  },
  {
    id: "SPORTS",
    title: "Sports",
    subtitle: "Matches, fight nights, races & more",
    icon: Trophy,
    iconColor: "#059669",
  },
  {
    id: "COMEDY",
    title: "Comedy & Theatre",
    subtitle: "Stand-up, open mics & stage plays",
    icon: Mic2,
    iconColor: "#d97706",
  },
];

/** Just the place: "Toca Koramangala | Koramangala 5th Block, Bangalore · Bengaluru" -> "Toca Koramangala". */
function shortVenueName(venue: string, city: string): string {
  const name = venue.split(/\s*\|\s*|\s+[·–-]\s+|,\s*/)[0].trim();
  const withoutCity = name.endsWith(` ${city}`) ? name.slice(0, -city.length).trim() : name;
  return withoutCity || venue;
}

export function DomainLanding({
  allShows,
  activeCity,
  liveBadge,
  onSelectDomain,
  onBackToCity,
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
        {liveBadge}
      </div>

      <div className="city-landing-top">
        <div className="landing-intro" style={{ margin: 0 }}>
          <h2>What are you in the mood for in {cityLabel}?</h2>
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
          const venues = Array.from(new Set(domainShows.map((s) => shortVenueName(s.venue, s.city))));
          const minPrice = domainShows.reduce(
            (min, s) => (s.min_price_paise < min ? s.min_price_paise : min),
            domainShows[0]?.min_price_paise ?? 0
          );

          const venuePreview =
            venues.length === 0
              ? `No shows listed in ${cityLabel}`
              : venues.length <= 2
              ? venues.join(" · ")
              : `${venues.slice(0, 2).join(" · ")} +${venues.length - 2} more`;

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
                <span className="pill">
                  {uniqueShows} {uniqueShows === 1 ? "Show" : "Shows"}
                </span>
              </div>

              <div>
                <h3 style={{ margin: "0 0 4px", fontSize: 19, fontWeight: 800 }}>{dom.title}</h3>
                <p style={{ margin: 0, fontSize: 13, color: "var(--ink-secondary)" }}>
                  {dom.subtitle}
                </p>
              </div>

              <div className="domain-card-foot">
                <span className="domain-card-venues">
                  <MapPin size={13} />
                  <span>{venuePreview}</span>
                </span>
                <span className="domain-card-price">
                  {minPrice > 0 ? `From ${formatINR(minPrice)}` : "Browse"} <ArrowRight size={14} />
                </span>
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
