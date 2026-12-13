import { useMemo, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  Calendar,
  Clock,
  Globe,
  MapPin,
  Search,
  Users,
} from "lucide-react";
import { formatINR } from "../api";
import { extractLanguages } from "../languages";
import type { ShowDomain, ShowSummary, ShowsOverview } from "../types";
import { DiscoveryHub } from "./DiscoveryHub";
import { ScrollStrip } from "./ScrollStrip";
import { ShowPoster } from "./ShowPoster";

export type DomainFilter = "ALL" | ShowDomain;
export type TimeBucket = "ALL" | "MORNING" | "AFTERNOON" | "EVENING" | "NIGHT";

interface ShowSelectorProps {
  shows: ShowSummary[];
  allShows: ShowSummary[];
  selectedShowId: number | null;
  onSelectShow: (showId: number) => void;
  onBackToDomains: () => void;
  onBackToCity: () => void;
  activeDomain: DomainFilter;
  onChangeDomain: (domain: DomainFilter) => void;
  activeCity: string;
  overview: ShowsOverview | null;
  liveBadge: ReactNode;
  onChangeCity: (city: string) => void;
  activeDate: string;
  onChangeDate: (dateKey: string) => void;
  activeTimeBucket: TimeBucket;
  onChangeTimeBucket: (bucket: TimeBucket) => void;
  activeExactTime: string;
  onChangeExactTime: (timeKey: string) => void;
  activeLanguage: string;
  onChangeLanguage: (lang: string) => void;
  cities: string[];
}

export function toLocalDateKey(isoOrDate: string | Date): string {
  const d = typeof isoOrDate === "string" ? new Date(isoOrDate) : isoOrDate;
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function toLocalTimeKey(isoOrDate: string | Date): string {
  const d = typeof isoOrDate === "string" ? new Date(isoOrDate) : isoOrDate;
  const h = String(d.getHours()).padStart(2, "0");
  const m = String(d.getMinutes()).padStart(2, "0");
  return `${h}:${m}`;
}

export function matchesTimeBucket(iso: string, bucket: TimeBucket): boolean {
  if (bucket === "ALL") return true;
  const hour = new Date(iso).getHours();
  if (bucket === "MORNING") return hour < 12;
  if (bucket === "AFTERNOON") return hour >= 12 && hour < 16;
  if (bucket === "EVENING") return hour >= 16 && hour < 20;
  return hour >= 20;
}

function formatTimeKeyLabel(hhmm: string): string {
  const [hStr, mStr] = hhmm.split(":");
  const dt = new Date();
  dt.setHours(Number(hStr), Number(mStr), 0, 0);
  return dt.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
}

function formatRelativeDate(iso: string): string {
  const dt = new Date(iso);
  const diffHours = (dt.getTime() - Date.now()) / 3_600_000;
  const timeStr = dt.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
  if (diffHours <= 8) return `Tonight · ${timeStr}`;
  if (diffHours <= 32) return `Tomorrow · ${timeStr}`;
  return dt.toLocaleDateString("en-IN", { day: "numeric", month: "short" }) + ` · ${timeStr}`;
}

function domainBadgeClass(domain: ShowDomain): string {
  if (domain === "MOVIES") return "pill-blue";
  if (domain === "CONCERTS") return "pill-rose";
  if (domain === "SPORTS") return "pill-emerald";
  return "pill-amber";
}

function domainFriendlyName(domain: DomainFilter): string {
  if (domain === "MOVIES") return "Movies";
  if (domain === "CONCERTS") return "Concerts";
  if (domain === "SPORTS") return "Sports";
  if (domain === "COMEDY") return "Comedy & Theatre";
  return "All Events";
}

export function ShowSelector({
  shows,
  allShows,
  onSelectShow,
  onBackToDomains,
  onBackToCity,
  activeDomain,
  onChangeDomain,
  activeCity,
  overview,
  liveBadge,
  onChangeCity,
  activeDate,
  onChangeDate,
  activeTimeBucket,
  onChangeTimeBucket,
  activeExactTime,
  onChangeExactTime,
  activeLanguage,
  onChangeLanguage,
  cities,
}: ShowSelectorProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const cityLabel = activeCity === "ALL" ? "All India" : activeCity;

  const today = new Date();
  const groupShows = (list: ShowSummary[]) => {
    const map = new Map<
      string,
      {
        primary: ShowSummary;
        venues: Set<string>;
        dates: Set<string>;
        slotTimes: Set<string>;
        languages: Set<string>;
        sampleTimes: string[];
        lastStartsAt: string;
        showCount: number;
        minPrice: number;
        totalAvail: number;
      }
    >();
    for (const s of list) {
      const key = `${s.domain}::${s.title}::${s.city}`;
      const dateKey = toLocalDateKey(s.starts_at);
      const timeKey = toLocalTimeKey(s.starts_at);
      const langs = extractLanguages(s.format_tag);
      const existing = map.get(key);
      if (!existing) {
        map.set(key, {
          primary: s,
          venues: new Set([s.venue]),
          dates: new Set([dateKey]),
          slotTimes: new Set([timeKey]),
          languages: new Set(langs),
          sampleTimes: [timeKey],
          lastStartsAt: s.starts_at,
          showCount: 1,
          minPrice: s.min_price_paise,
          totalAvail: s.available_count,
        });
      } else {
        existing.venues.add(s.venue);
        existing.dates.add(dateKey);
        langs.forEach((l) => existing.languages.add(l));
        if (!existing.slotTimes.has(timeKey)) {
          existing.slotTimes.add(timeKey);
          existing.sampleTimes.push(timeKey);
        }
        if (s.starts_at > existing.lastStartsAt) existing.lastStartsAt = s.starts_at;
        existing.showCount += 1;
        if (s.min_price_paise < existing.minPrice) existing.minPrice = s.min_price_paise;
        existing.totalAvail += s.available_count;
      }
    }
    return Array.from(map.values()).map((entry) => ({
      primary: entry.primary,
      venueCount: entry.venues.size,
      dayCount: entry.dates.size,
      languages: Array.from(entry.languages),
      sampleTimes: entry.sampleTimes.sort().slice(0, 4),
      lastStartsAt: entry.lastStartsAt,
      showCount: entry.showCount,
      minPrice: entry.minPrice,
      totalAvail: entry.totalAvail,
    }));
  };

  // Distinct languages available for current city + domain
  const availableLanguages = useMemo(() => {
    const langs = new Map<string, number>();
    const scoped = allShows.filter(
      (s) =>
        (activeDomain === "ALL" || s.domain === activeDomain) &&
        (activeCity === "ALL" || s.city === activeCity)
    );
    const seenTitleLang = new Set<string>();
    for (const s of scoped) {
      for (const lang of extractLanguages(s.format_tag)) {
        const k = `${s.domain}::${s.title}::${s.city}::${lang}`;
        if (!seenTitleLang.has(k)) {
          seenTitleLang.add(k);
          langs.set(lang, (langs.get(lang) ?? 0) + 1);
        }
      }
    }
    return Array.from(langs.entries()).sort((a, b) => b[1] - a[1]);
  }, [allShows, activeDomain, activeCity]);

  // Distinct showtimes available for current city + domain + date
  const availableShowtimes = useMemo(() => {
    const times = new Set<string>();
    for (const s of allShows) {
      if (activeDomain !== "ALL" && s.domain !== activeDomain) continue;
      if (activeCity !== "ALL" && s.city !== activeCity) continue;
      if (activeDate !== "ALL" && toLocalDateKey(s.starts_at) !== activeDate) continue;
      times.add(toLocalTimeKey(s.starts_at));
    }
    return Array.from(times).sort();
  }, [allShows, activeDomain, activeCity, activeDate]);

  // Domain pills scoped to the selected city
  const cityScopedShows = useMemo(
    () => (activeCity === "ALL" ? allShows : allShows.filter((s) => s.city === activeCity)),
    [allShows, activeCity]
  );

  const categoryShows = useMemo(
    () =>
      activeDomain === "ALL" ? cityScopedShows : cityScopedShows.filter((s) => s.domain === activeDomain),
    [cityScopedShows, activeDomain]
  );

  // Only dates that have something on, plus the picked one if it has since emptied.
  const calendarDays = useMemo(() => {
    const keys = new Set(categoryShows.map((s) => toLocalDateKey(s.starts_at)));
    if (activeDate !== "ALL") keys.add(activeDate);
    const now = new Date();
    const todayKey = toLocalDateKey(now);
    const tomorrow = new Date(now);
    tomorrow.setDate(now.getDate() + 1);
    const tomorrowKey = toLocalDateKey(tomorrow);
    return Array.from(keys)
      .sort()
      .map((key) => {
        const d = new Date(`${key}T12:00:00`);
        return {
          key,
          dayLabel:
            key === todayKey
              ? "Today"
              : key === tomorrowKey
              ? "Tmrw"
              : d.toLocaleDateString("en-IN", { weekday: "short" }),
          numLabel: d.toLocaleDateString("en-IN", { day: "numeric", month: "short" }),
        };
      });
  }, [categoryShows, activeDate]);

  const countForDomainInCity = (domain: DomainFilter) => {
    const matching = cityScopedShows.filter(
      (s) =>
        (domain === "ALL" || s.domain === domain) &&
        (activeDate === "ALL" || toLocalDateKey(s.starts_at) === activeDate)
    );
    return groupShows(matching).length;
  };

  // Cities that currently have shows in the selected domain
  const domainShows = useMemo(
    () =>
      allShows.filter((s) => (activeDomain === "ALL" ? true : s.domain === activeDomain)),
    [allShows, activeDomain]
  );

  const availableCitiesInDomain = useMemo(() => {
    const counts = new Map<string, number>();
    const grouped = groupShows(domainShows);
    for (const { primary } of grouped) {
      counts.set(primary.city, (counts.get(primary.city) ?? 0) + 1);
    }
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  }, [domainShows, activeDate]);

  // Only the open city's showtimes are loaded, so the other counts come from the overview.
  const countForCity = (city: string) => {
    const byDomain = overview?.cities[city] ?? {};
    return activeDomain === "ALL"
      ? Object.values(byDomain).reduce((a, b) => a + b, 0)
      : byDomain[activeDomain] ?? 0;
  };

  const q = searchQuery.trim().toLowerCase();
  const visibleCards = useMemo(() => {
    const filtered = q
      ? shows.filter(
          (s) =>
            s.title.toLowerCase().includes(q) ||
            s.venue.toLowerCase().includes(q) ||
            s.city.toLowerCase().includes(q) ||
            s.category.toLowerCase().includes(q) ||
            s.format_tag.toLowerCase().includes(q)
        )
      : shows;
    return groupShows(filtered);
  }, [shows, q, activeDate]);

  const domainOptions: DomainFilter[] = ["ALL", "MOVIES", "CONCERTS", "SPORTS", "COMEDY"];

  return (
    <section aria-label="Categories, dates, and shows">
      <div className="subpage-header">
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="back-btn" onClick={onBackToDomains}>
            <ArrowLeft size={14} /> Categories
          </button>
          <button type="button" className="back-btn" onClick={onBackToCity}>
            <MapPin size={13} color="var(--brand)" /> {cityLabel}
          </button>
        </div>
        {liveBadge}
      </div>

      <div className="district-bar" style={{ marginTop: 8 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 20, fontWeight: 800 }}>
            {activeDomain === "ALL" ? "All Events" : `All ${domainFriendlyName(activeDomain)}`} in {cityLabel}
          </h2>
          <div style={{ fontSize: 12.5, color: "var(--ink-muted)", marginTop: 3 }}>
            {visibleCards.length} {visibleCards.length === 1 ? "experience" : "experiences"} available · Pick a date or showtime
          </div>
        </div>

        <div className="district-controls">
          <div className="search-pill">
            <Search size={13} color="var(--ink-muted)" />
            <input
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search shows, artists, venues..."
              aria-label="Search shows"
            />
          </div>

          <div className="city-filter">
            <MapPin size={13} color="var(--brand)" />
            <span>City:</span>
            <select
              aria-label="Select any Indian city"
              value={activeCity}
              onChange={(e) => onChangeCity(e.target.value)}
            >
              <option value="ALL">All Available Cities</option>
              {cities.map((c) => {
                const cnt = countForCity(c);
                return (
                  <option key={c} value={c}>
                    {cnt > 0 ? `${c} (${cnt})` : c}
                  </option>
                );
              })}
            </select>
          </div>
        </div>
      </div>

      <div className="sticky-filters">
      {/* Category pills only shown when browsing All Events */}
      {activeDomain === "ALL" && (
        <div className="location-pills-row" role="group" aria-label="Switch category">
          {domainOptions.map((dom) => (
            <button
              key={dom}
              type="button"
              className={`domain-pill ${activeDomain === dom ? "active" : ""}`}
              onClick={() => onChangeDomain(dom)}
            >
              {domainFriendlyName(dom)}
              <span className="domain-count">{countForDomainInCity(dom)}</span>
            </button>
          ))}
        </div>
      )}

      {activeCity === "ALL" && availableCitiesInDomain.length > 0 && (
        <div className="location-pills-row" role="group" aria-label="Available locations">
          {availableCitiesInDomain.map(([cityName, cnt]) => (
            <button
              key={cityName}
              type="button"
              className={`domain-pill ${activeCity === cityName ? "active" : ""}`}
              onClick={() => onChangeCity(cityName)}
            >
              <MapPin size={12} /> {cityName}
              <span className="domain-count">{cnt}</span>
            </button>
          ))}
        </div>
      )}

      {/* Calendar Date Strip */}
      <ScrollStrip label="Filter by date">
        <button
          type="button"
          className={`date-chip ${activeDate === "ALL" ? "active" : ""}`}
          onClick={() => onChangeDate("ALL")}
        >
          <span className="date-chip-day">Any</span>
          <span className="date-chip-num">All Dates</span>
        </button>

        {calendarDays.map((day) => (
          <button
            key={day.key}
            type="button"
            className={`date-chip ${activeDate === day.key ? "active" : ""}`}
            onClick={() => onChangeDate(day.key)}
          >
            <span className="date-chip-day">{day.dayLabel}</span>
            <span className="date-chip-num">{day.numLabel}</span>
          </button>
        ))}

        <label className="calendar-input-pill" title="Pick any calendar date">
          <Calendar size={13} color="var(--brand)" />
          <input
            type="date"
            min={toLocalDateKey(today)}
            value={activeDate === "ALL" ? "" : activeDate}
            onChange={(e) => onChangeDate(e.target.value || "ALL")}
            aria-label="Pick a specific calendar date"
          />
        </label>
      </ScrollStrip>

      </div>

      {/* Time-of-Day & Exact Time Filter Row (Movies only) */}
      {activeDomain === "MOVIES" && (
        <div className="time-filter-row" role="group" aria-label="Filter by showtime">
          {(
            [
              ["ALL", "All Times"],
              ["MORNING", "Morning"],
              ["AFTERNOON", "Afternoon"],
              ["EVENING", "Evening"],
              ["NIGHT", "Night"],
            ] as [TimeBucket, string][]
          ).map(([bucket, label]) => (
            <button
              key={bucket}
              type="button"
              className={`domain-pill ${activeTimeBucket === bucket ? "active" : ""}`}
              onClick={() => {
                onChangeTimeBucket(bucket);
                onChangeExactTime("ALL");
              }}
            >
              {bucket === "ALL" && <Clock size={12} />}
              {label}
            </button>
          ))}

          {availableShowtimes.length > 0 && (
            <div className="city-filter" style={{ marginLeft: "auto" }}>
              <Clock size={13} color="var(--brand)" />
              <span>Showtime:</span>
              <select
                aria-label="Select exact showtime"
                value={activeExactTime}
                onChange={(e) => {
                  onChangeExactTime(e.target.value);
                  if (e.target.value !== "ALL") onChangeTimeBucket("ALL");
                }}
              >
                <option value="ALL">Any Time</option>
                {availableShowtimes.map((hhmm) => (
                  <option key={hhmm} value={hhmm}>
                    {formatTimeKeyLabel(hhmm)}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
      )}

      {/* Language filter only when Movies or Comedy have multiple languages */}
      {(activeDomain === "MOVIES" || activeDomain === "COMEDY") &&
        availableLanguages.length > 1 && (
          <div className="time-filter-row" role="group" aria-label="Choose preferred language">
            <button
              type="button"
              className={`domain-pill ${activeLanguage === "ALL" ? "active" : ""}`}
              onClick={() => onChangeLanguage("ALL")}
            >
              <Globe size={12} /> All Languages
            </button>
            {availableLanguages.map(([lang, cnt]) => (
              <button
                key={lang}
                type="button"
                className={`domain-pill ${activeLanguage === lang ? "active" : ""}`}
                onClick={() => onChangeLanguage(lang)}
              >
                {lang}
                <span className="domain-count">{cnt}</span>
              </button>
            ))}
          </div>
        )}

      {/* Banner and rows follow the filters above; a search goes straight to its results. */}
      {!q && visibleCards.length > 0 && (
        <>
          <DiscoveryHub
            key={`${activeCity}-${activeDomain}`}
            shows={shows}
            cityLabel={cityLabel}
            onSelectShow={onSelectShow}
          />
          <h3 className="all-shows-title">
            Browse all {visibleCards.length}{" "}
            {activeDomain === "ALL" ? "events" : domainFriendlyName(activeDomain).toLowerCase()}
          </h3>
        </>
      )}

      {visibleCards.length === 0 ? (
        <div className="card" style={{ marginTop: 14, textAlign: "center" }}>
          <p style={{ margin: "0 0 12px", color: "var(--ink-secondary)", fontSize: 13.5 }}>
            No {domainFriendlyName(activeDomain).toLowerCase()} shows scheduled
            {activeDate !== "ALL" ? ` on ${activeDate}` : ""}
            {activeCity !== "ALL" ? ` in ${activeCity}` : ""}.
          </p>
          <div style={{ display: "flex", justifyContent: "center", gap: 8, flexWrap: "wrap" }}>
            {activeDate !== "ALL" && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => onChangeDate("ALL")}
              >
                Show All Dates
              </button>
            )}
            {(activeTimeBucket !== "ALL" || activeExactTime !== "ALL") && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  onChangeTimeBucket("ALL");
                  onChangeExactTime("ALL");
                }}
              >
                Show All Times
              </button>
            )}
            {activeLanguage !== "ALL" && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => onChangeLanguage("ALL")}
              >
                Show All Languages
              </button>
            )}
            {searchQuery && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setSearchQuery("")}
              >
                Clear Search
              </button>
            )}
            {activeCity !== "ALL" && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => onChangeCity("ALL")}
              >
                Show All Available Cities
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="shows-grid">
          {visibleCards.map(({ primary: show, venueCount, languages, showCount, minPrice }) => (
            <button
              key={show.id}
              type="button"
              className="district-card"
              onClick={() => onSelectShow(show.id)}
            >
              <div className={`district-poster domain-${show.domain}`}>
                <ShowPoster title={show.title} domain={show.domain} />
                <div className="poster-top-row">
                  <span
                    className={`pill ${domainBadgeClass(show.domain)}`}
                    style={{ background: "#ffffff" }}
                  >
                    {show.category}
                  </span>
                  {show.waiting_room_enabled ? (
                    <span className="pill pill-amber" style={{ background: "#ffffff" }}>
                      <Users size={11} /> Queue
                    </span>
                  ) : (
                    <span className="pill" style={{ background: "rgba(255,255,255,0.85)" }}>
                      {show.city}
                    </span>
                  )}
                </div>
              </div>

              <div className="district-card-body">
                <div className="poster-title-preview">{show.title}</div>
                {show.domain === "MOVIES" ? (
                  <>
                    <div style={{ fontSize: 12, color: "var(--ink-secondary)", fontWeight: 500 }}>
                      {activeLanguage !== "ALL"
                        ? activeLanguage
                        : languages.length > 0
                        ? languages.join(", ")
                        : show.format_tag}
                    </div>
                    <p className="show-meta" style={{ marginTop: 5, marginBottom: 0 }}>
                      <MapPin size={12} style={{ verticalAlign: "-2px", marginRight: 4 }} />
                      {venueCount > 1
                        ? `${venueCount} Theatres in ${show.city}`
                        : show.venue}
                    </p>
                  </>
                ) : (
                  <>
                    <p className="show-meta" style={{ marginTop: 2, marginBottom: 0 }}>
                      <MapPin size={12} style={{ verticalAlign: "-2px", marginRight: 4 }} />
                      {venueCount > 1
                        ? `${venueCount} Venues in ${show.city}`
                        : show.venue}
                    </p>
                    <p className="show-meta" style={{ marginTop: 4, marginBottom: 0 }}>
                      <Calendar size={12} style={{ verticalAlign: "-2px", marginRight: 4 }} />
                      {formatRelativeDate(show.starts_at)}
                    </p>
                  </>
                )}

                <div className="show-footer" style={{ marginTop: "auto", paddingTop: 10 }}>
                  <span className="price-tag">From {formatINR(minPrice)}</span>
                  <div className="show-counts">
                    <span style={{ color: "var(--emerald)" }}>
                      {showCount > 1 ? "Book →" : `${show.available_count} Left`}
                    </span>
                  </div>
                </div>
              </div>
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
