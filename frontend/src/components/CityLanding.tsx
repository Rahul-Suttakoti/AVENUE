import { useMemo, useState } from "react";
import { ArrowRight, Building2, Globe, MapPin, Search } from "lucide-react";
import type { ShowSummary } from "../types";

interface CityLandingProps {
  cities: string[];
  allShows: ShowSummary[];
  onSelectCity: (city: string) => void;
}

const FEATURED_CITY_ORDER = [
  "Mumbai",
  "Delhi NCR",
  "Bengaluru",
  "Hyderabad",
  "Pune",
  "Chennai",
  "Kolkata",
  "Goa",
  "Ahmedabad",
  "Jaipur",
  "Chandigarh",
  "Lucknow",
];

export function CityLanding({ cities, allShows, onSelectCity }: CityLandingProps) {
  const [cityQuery, setCityQuery] = useState("");

  const cityStats = useMemo(() => {
    const stats = new Map<string, { showTitles: Set<string>; domains: Set<string> }>();
    for (const s of allShows) {
      let entry = stats.get(s.city);
      if (!entry) {
        entry = {
          showTitles: new Set(),
          domains: new Set(),
        };
        stats.set(s.city, entry);
      }
      entry.showTitles.add(`${s.domain}::${s.title}`);
      entry.domains.add(s.domain);
    }
    return stats;
  }, [allShows]);

  const q = cityQuery.trim().toLowerCase();

  const popularCities = useMemo(() => {
    const activePopular = FEATURED_CITY_ORDER.filter((c) => cities.includes(c));
    if (!q) return activePopular;
    return activePopular.filter((c) => c.toLowerCase().includes(q));
  }, [cities, q]);

  const otherCities = useMemo(() => {
    const popularSet = new Set(FEATURED_CITY_ORDER);
    return cities.filter((c) => !popularSet.has(c) && (!q || c.toLowerCase().includes(q)));
  }, [cities, q]);

  const totalUniqueShows = useMemo(
    () => new Set(allShows.map((s) => `${s.domain}::${s.title}::${s.city}`)).size,
    [allShows]
  );

  return (
    <section aria-label="Choose your city">
      <div className="city-landing-top">
        <div className="landing-intro" style={{ margin: 0 }}>
          <h2>Your city. Your experiences.</h2>
          <p>Movies · Events · Experiences. Pick your city to see what's on near you.</p>
        </div>

        <div className="district-controls">
          <div className="search-pill" style={{ minWidth: 260 }}>
            <Search size={14} color="var(--ink-muted)" />
            <input
              type="search"
              value={cityQuery}
              onChange={(e) => setCityQuery(e.target.value)}
              placeholder="Search any city in India..."
              aria-label="Search Indian cities"
            />
          </div>

          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => onSelectCity("ALL")}
          >
            <Globe size={13} /> All India ({totalUniqueShows})
          </button>
        </div>
      </div>

      {popularCities.length > 0 && (
        <div style={{ marginTop: 18 }}>
          <div className="city-section-label">Popular Cities</div>
          <div className="popular-cities-grid">
            {popularCities.map((city) => {
              const stat = cityStats.get(city);
              const count = stat?.showTitles.size ?? 0;
              const domainCount = stat?.domains.size ?? 0;
              return (
                <button
                  key={city}
                  type="button"
                  className="city-hero-card"
                  onClick={() => onSelectCity(city)}
                >
                  <div className="city-card-head">
                    <div className="city-icon-badge">
                      <Building2 size={18} color="var(--brand)" />
                    </div>
                    <span className={`pill ${count > 0 ? "pill-blue" : ""}`}>
                      {count > 0 ? `${count} ${count === 1 ? "Show" : "Shows"}` : "Coming Soon"}
                    </span>
                  </div>

                  <div style={{ fontSize: 16, fontWeight: 800, color: "var(--ink-primary)" }}>
                    {city}
                  </div>

                  <div className="city-card-foot">
                    <span style={{ color: "var(--ink-secondary)", fontSize: 12 }}>
                      {domainCount > 0
                        ? `${domainCount} ${domainCount === 1 ? "Category" : "Categories"}`
                        : "Explore city"}
                    </span>
                    <ArrowRight size={14} color="var(--brand)" />
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <div style={{ marginTop: 22 }}>
        <div className="city-section-label">
          {q ? "Matching Cities" : "All Other Cities Across India"}
        </div>

        {otherCities.length === 0 && popularCities.length === 0 ? (
          <div className="card" style={{ marginTop: 10, textAlign: "center" }}>
            <p style={{ margin: "0 0 10px", fontSize: 13.5, color: "var(--ink-secondary)" }}>
              No city matched "{cityQuery}".
            </p>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setCityQuery("")}
            >
              Show All Cities
            </button>
          </div>
        ) : (
          <div className="all-cities-pills">
            {otherCities.map((city) => {
              const count = cityStats.get(city)?.showTitles.size ?? 0;
              return (
                <button
                  key={city}
                  type="button"
                  className="city-pill-btn"
                  onClick={() => onSelectCity(city)}
                >
                  <MapPin size={12} color="var(--brand)" />
                  <span>{city}</span>
                  {count > 0 && <span className="domain-count">{count}</span>}
                </button>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
