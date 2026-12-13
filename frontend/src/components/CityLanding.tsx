import { useMemo, useState } from "react";
import { ArrowRight, Building2, Globe, MapPin, Search } from "lucide-react";
import type { ShowsOverview } from "../types";

interface CityLandingProps {
  cities: string[];
  overview: ShowsOverview | null;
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

export function CityLanding({ cities, overview, onSelectCity }: CityLandingProps) {
  const [cityQuery, setCityQuery] = useState("");

  const cityStats = useMemo(
    () =>
      new Map(
        Object.entries(overview?.cities ?? {}).map(([city, byDomain]) => {
          const counts = Object.values(byDomain);
          return [city, { shows: counts.reduce((a, b) => a + b, 0), categories: counts.length }];
        })
      ),
    [overview]
  );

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

  // A to Z groups once the list is too long to scan as one block.
  const cityGroups = useMemo(() => {
    if (otherCities.length <= 60) return [{ letter: "", names: otherCities }];
    const groups = new Map<string, string[]>();
    for (const c of otherCities) {
      const letter = c[0].toUpperCase();
      groups.set(letter, [...(groups.get(letter) ?? []), c]);
    }
    return Array.from(groups, ([letter, names]) => ({ letter, names }));
  }, [otherCities]);

  const totalUniqueShows = useMemo(
    () => Array.from(cityStats.values()).reduce((sum, c) => sum + c.shows, 0),
    [cityStats]
  );

  return (
    <section aria-label="Choose your city">
      <div className="city-landing-top">
        <div className="landing-intro" style={{ margin: 0 }}>
          <h2>Your city. Your experiences.</h2>
          <p>Movies · Events · Dining · Experiences</p>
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
              const count = stat?.shows ?? 0;
              const domainCount = stat?.categories ?? 0;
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
          {q ? "Matching Cities" : "All Cities A to Z"}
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
          cityGroups.map(({ letter, names }) => (
          <div key={letter} className="city-letter-group">
          {letter && <div className="city-letter">{letter}</div>}
          <div className="all-cities-pills">
            {names.map((city) => {
              const count = cityStats.get(city)?.shows ?? 0;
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
          </div>
          ))
        )}
      </div>
    </section>
  );
}
