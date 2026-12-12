import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowLeft, Calendar, Globe, Lock, MapPin } from "lucide-react";
import { api, formatINR, getStoredToken, setStoredToken } from "./api";
import { PAN_INDIA_CITIES } from "./cities";
import { AdminConsole } from "./components/AdminConsole";
import { AuditCenter } from "./components/AuditCenter";
import { AuthModal } from "./components/AuthModal";
import { CancelTicketModal } from "./components/CancelTicketModal";
import { CheckoutPage } from "./components/CheckoutPage";
import { CityLanding } from "./components/CityLanding";
import { DomainLanding } from "./components/DomainLanding";
import { Header, type AppView } from "./components/Header";
import { MyTicketsPage } from "./components/MyTicketsPage";
import { SeatMap } from "./components/SeatMap";
import {
  ShowSelector,
  matchesTimeBucket,
  toLocalDateKey,
  toLocalTimeKey,
  type DomainFilter,
  type TimeBucket,
} from "./components/ShowSelector";
import { WaitingRoomBanner } from "./components/WaitingRoomBanner";
import { extractLanguages, showSupportsLanguage } from "./languages";
import type {
  AuthUser,
  Booking,
  CancellationPreview,
  Seat,
  SeatMapResponse,
  ShowSummary,
  WaitingRoomStatus,
} from "./types";

type BookingStep = "city" | "domains" | "shows" | "seats" | "payment";

export function App() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [activeView, setActiveView] = useState<AppView>("booking");
  const [bookingStep, setBookingStep] = useState<BookingStep>("city");

  const [allShows, setAllShows] = useState<ShowSummary[]>([]);
  const [activeDomain, setActiveDomain] = useState<DomainFilter>("MOVIES");
  const [activeCity, setActiveCity] = useState<string>("ALL");
  const [activeDate, setActiveDate] = useState<string>("ALL");
  const [activeTimeBucket, setActiveTimeBucket] = useState<TimeBucket>("ALL");
  const [activeExactTime, setActiveExactTime] = useState<string>("ALL");
  const [activeLanguage, setActiveLanguage] = useState<string>("ALL");
  const [selectedShowLanguage, setSelectedShowLanguage] = useState<string>("ALL");
  const [selectedShowId, setSelectedShowId] = useState<number | null>(null);
  const [seatMap, setSeatMap] = useState<SeatMapResponse | null>(null);
  const [selectedSeatIds, setSelectedSeatIds] = useState<number[]>([]);
  const [activeBooking, setActiveBooking] = useState<Booking | null>(null);
  const [allUserBookings, setAllUserBookings] = useState<Booking[]>([]);
  const [waitingRoom, setWaitingRoom] = useState<WaitingRoomStatus | null>(null);
  const [holding, setHolding] = useState(false);
  const [cancelTargetBooking, setCancelTargetBooking] = useState<Booking | null>(null);
  const [cancelPreview, setCancelPreview] = useState<CancellationPreview | null>(null);
  const [cancelLoading, setCancelLoading] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: "info" | "error" | "success"; text: string } | null>(
    null
  );

  const filteredShows = useMemo(
    () =>
      allShows.filter((s) => {
        if (activeDomain !== "ALL" && s.domain !== activeDomain) return false;
        if (activeCity !== "ALL" && s.city !== activeCity) return false;
        if (activeDate !== "ALL" && toLocalDateKey(s.starts_at) !== activeDate) return false;
        if (!matchesTimeBucket(s.starts_at, activeTimeBucket)) return false;
        if (activeExactTime !== "ALL" && toLocalTimeKey(s.starts_at) !== activeExactTime)
          return false;
        if (!showSupportsLanguage(s.format_tag, activeLanguage)) return false;
        return true;
      }),
    [
      allShows,
      activeDomain,
      activeCity,
      activeDate,
      activeTimeBucket,
      activeExactTime,
      activeLanguage,
    ]
  );

  // All upcoming dates, theaters/venues, and showtimes for the selected (domain, title, city)
  const siblingShows = useMemo(() => {
    if (selectedShowId === null) return [];
    const current = allShows.find((s) => s.id === selectedShowId);
    if (!current) return [];
    return allShows.filter(
      (s) => s.title === current.title && s.city === current.city && s.domain === current.domain
    );
  }, [allShows, selectedShowId]);

  const availableShowLanguages = useMemo(() => {
    const langs = new Set<string>();
    for (const s of siblingShows) {
      extractLanguages(s.format_tag).forEach((l) => langs.add(l));
    }
    return Array.from(langs);
  }, [siblingShows]);

  const filteredSiblingShows = useMemo(() => {
    if (selectedShowLanguage === "ALL") return siblingShows;
    const matches = siblingShows.filter((s) =>
      showSupportsLanguage(s.format_tag, selectedShowLanguage)
    );
    return matches.length > 0 ? matches : siblingShows;
  }, [siblingShows, selectedShowLanguage]);

  const siblingGroupedByDate = useMemo(() => {
    const groups = new Map<
      string,
      {
        label: string;
        day: string;
        venues: Map<string, ShowSummary[]>;
      }
    >();
    for (const slot of filteredSiblingShows) {
      const key = toLocalDateKey(slot.starts_at);
      let entry = groups.get(key);
      if (!entry) {
        const dt = new Date(slot.starts_at);
        entry = {
          day: dt.toLocaleDateString("en-IN", { weekday: "short" }),
          label: dt.toLocaleDateString("en-IN", { day: "numeric", month: "short" }),
          venues: new Map(),
        };
        groups.set(key, entry);
      }
      const list = entry.venues.get(slot.venue) ?? [];
      list.push(slot);
      entry.venues.set(slot.venue, list);
    }
    return Array.from(groups.entries())
      .sort((a, b) => a[0].localeCompare(b[0]))
      .map(([dateKey, val]) => ({
        dateKey,
        day: val.day,
        label: val.label,
        venues: Array.from(val.venues.entries()).map(([venueName, slots]) => ({
          venueName,
          slots,
        })),
      }));
  }, [filteredSiblingShows]);

  const activeSlotDateKey = useMemo(() => {
    const current = allShows.find((s) => s.id === selectedShowId);
    return current ? toLocalDateKey(current.starts_at) : null;
  }, [allShows, selectedShowId]);

  const activeDateVenues = useMemo(() => {
    if (!activeSlotDateKey) return [];
    return siblingGroupedByDate.find((g) => g.dateKey === activeSlotDateKey)?.venues ?? [];
  }, [siblingGroupedByDate, activeSlotDateKey]);

  const cities = useMemo(
    () =>
      Array.from(new Set([...PAN_INDIA_CITIES, ...allShows.map((s) => s.city)])).sort((a, b) =>
        a.localeCompare(b)
      ),
    [allShows]
  );

  useEffect(() => {
    (async () => {
      try {
        const s = await api.listShows();
        setAllShows(s);

        if (getStoredToken()) {
          try {
            const me = await api.getMe();
            setUser(me);
          } catch {
            setStoredToken(null);
          }
        }
      } catch (err) {
        setBanner({
          kind: "error",
          text: err instanceof Error ? err.message : "Could not load upcoming events.",
        });
      }
    })();
  }, []);

  const refreshBookings = useCallback(async () => {
    if (!user || user.role !== "CUSTOMER") {
      setAllUserBookings([]);
      return;
    }
    const list = await api.listBookings();
    setAllUserBookings(list);
  }, [user]);

  const loadShowSeats = useCallback(
    async (showId: number, bypassCache = false) => {
      const [showsRes, mapRes] = await Promise.all([
        api.listShows(),
        api.getSeatMap(showId, bypassCache),
      ]);
      setAllShows(showsRes);
      setSeatMap(mapRes);

      if (user) {
        if (user.role === "CUSTOMER") {
          const [wrRes] = await Promise.all([api.joinWaitingRoom(showId), refreshBookings()]);
          setWaitingRoom(wrRes);
        } else {
          setWaitingRoom(null);
        }
      } else {
        setWaitingRoom(null);
      }
    },
    [user, refreshBookings]
  );

  useEffect(() => {
    refreshBookings().catch(() => {});
  }, [refreshBookings]);

  // Periodically refresh live show listings on City / Category / Explore views
  useEffect(() => {
    if (
      activeView !== "booking" ||
      (bookingStep !== "city" && bookingStep !== "domains" && bookingStep !== "shows")
    ) {
      return;
    }
    const id = window.setInterval(() => {
      api
        .listShows()
        .then(setAllShows)
        .catch(() => {});
    }, 10000);
    return () => window.clearInterval(id);
  }, [activeView, bookingStep]);

  // Keep activeView strictly within the sections the signed-in role is authorized to see
  useEffect(() => {
    const canSeeTickets = user !== null && user.role === "CUSTOMER";
    const canSeeAudit = user !== null && (user.role === "AUDITOR" || user.role === "ADMIN");
    const canSeeAdmin = user !== null && user.role === "ADMIN";

    if (activeView === "tickets" && !canSeeTickets) {
      setActiveView("booking");
    } else if (activeView === "audit" && !canSeeAudit) {
      setActiveView("booking");
    } else if (activeView === "admin" && !canSeeAdmin) {
      setActiveView(user?.role === "AUDITOR" ? "audit" : "booking");
    }
  }, [user, activeView]);

  useEffect(() => {
    if (bookingStep !== "seats" || selectedShowId === null) return;
    loadShowSeats(selectedShowId).catch((err) =>
      setBanner({ kind: "error", text: err instanceof Error ? err.message : "Failed loading seats." })
    );
    const id = window.setInterval(() => {
      loadShowSeats(selectedShowId).catch(() => {});
    }, 5000);
    return () => window.clearInterval(id);
  }, [bookingStep, selectedShowId, user, loadShowSeats]);

  const handleSelectCity = (city: string) => {
    setActiveCity(city);
    setActiveDate("ALL");
    setActiveTimeBucket("ALL");
    setActiveExactTime("ALL");
    setActiveLanguage("ALL");
    setBanner(null);
    setBookingStep("domains");
  };

  const handleSelectDomain = (domain: DomainFilter) => {
    setActiveDomain(domain);
    setActiveDate("ALL");
    setActiveTimeBucket("ALL");
    setActiveExactTime("ALL");
    setActiveLanguage("ALL");
    setBanner(null);
    setBookingStep("shows");
  };

  const handleOpenShowSeats = (showId: number) => {
    let targetId = showId;
    const clicked = allShows.find((s) => s.id === showId);
    if (
      clicked &&
      (activeDate !== "ALL" ||
        activeTimeBucket !== "ALL" ||
        activeExactTime !== "ALL" ||
        activeLanguage !== "ALL")
    ) {
      const match = allShows.find(
        (s) =>
          s.domain === clicked.domain &&
          s.title === clicked.title &&
          s.city === clicked.city &&
          (activeDate === "ALL" || toLocalDateKey(s.starts_at) === activeDate) &&
          matchesTimeBucket(s.starts_at, activeTimeBucket) &&
          (activeExactTime === "ALL" || toLocalTimeKey(s.starts_at) === activeExactTime) &&
          showSupportsLanguage(s.format_tag, activeLanguage)
      );
      if (match) targetId = match.id;
    }
    const targetObj = allShows.find((s) => s.id === targetId);
    const langs = targetObj ? extractLanguages(targetObj.format_tag) : [];
    if (activeLanguage !== "ALL") {
      setSelectedShowLanguage(activeLanguage);
    } else if (langs.length === 1) {
      setSelectedShowLanguage(langs[0]);
    } else {
      setSelectedShowLanguage("ALL");
    }
    setSelectedShowId(targetId);
    setSelectedSeatIds([]);
    setSeatMap(null);
    setBanner(null);
    setBookingStep("seats");
  };

  const handleLogin = async (username: string, password: string) => {
    const res = await api.login(username, password);
    setStoredToken(res.access_token);
    setUser(res.user);
    // Every role lands on the home page after login; the Organizer Portal and
    // Audit Center stay reachable from the header for admins and auditors.
    setActiveView("booking");
    if (res.user.role !== "CUSTOMER") {
      setBookingStep("city");
    }
    setBanner({ kind: "success", text: `Welcome back, ${res.user.display_name}!` });
  };

  const handleRegister = async (username: string, displayName: string, password: string) => {
    const res = await api.register(username, displayName, password);
    setStoredToken(res.access_token);
    setUser(res.user);
    setBanner({
      kind: "success",
      text: `Account created! Welcome to AVENUE, ${res.user.display_name}.`,
    });
  };

  const handleOAuthComplete = (res: { access_token: string; user: AuthUser }) => {
    setStoredToken(res.access_token);
    setUser(res.user);
    setActiveView("booking");
    setBanner({
      kind: "success",
      text: `Signed in! Welcome to AVENUE, ${res.user.display_name}.`,
    });
  };

  // Handle external OAuth redirect callback (/oauth-callback/google?code=...&state=...)
  useEffect(() => {
    const match = window.location.pathname.match(/^\/oauth-callback\/(google|github)$/);
    if (!match) return;
    const provider = match[1] as "google" | "github";
    const qs = new URLSearchParams(window.location.search);
    const code = qs.get("code");
    const state = qs.get("state");
    if (!code || !state) return;
    api
      .oauthCallback(provider, { state, code })
      .then((res) => {
        window.history.replaceState({}, "", "/");
        handleOAuthComplete(res);
      })
      .catch((err) => {
        window.history.replaceState({}, "", "/");
        setBanner({
          kind: "error",
          text: err instanceof Error ? err.message : "Social sign-in failed.",
        });
      });
  }, []);

  const handleLogout = async () => {
    try {
      await api.logout();
    } catch {
      // Ignore if token already expired; still clear local session
    }
    setStoredToken(null);
    setUser(null);
    setAllUserBookings([]);
    setActiveBooking(null);
    setSelectedSeatIds([]);
    setActiveView("booking");
    setBookingStep("city");
    setBanner({ kind: "info", text: "You have signed out." });
  };

  const handleToggleSeat = (seat: Seat) => {
    setSelectedSeatIds((prev) =>
      prev.includes(seat.id) ? prev.filter((id) => id !== seat.id) : [...prev, seat.id].slice(0, 10)
    );
  };

  const handleProceedToPayment = async () => {
    if (selectedShowId === null || selectedSeatIds.length === 0) return;
    if (!user) {
      setAuthModalOpen(true);
      return;
    }
    setHolding(true);
    setBanner(null);
    try {
      const booking = await api.holdSeats({
        show_id: selectedShowId,
        seat_ids: selectedSeatIds,
        lock_mode: "auto",
      });
      setSelectedSeatIds([]);
      setActiveBooking(booking);
      await refreshBookings();
      setBookingStep("payment");
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not reserve those seats.",
      });
      await loadShowSeats(selectedShowId, true);
    } finally {
      setHolding(false);
    }
  };

  const handleCancelReservation = async (bookingId: string) => {
    try {
      await api.releaseBooking(bookingId);
      setBanner({ kind: "info", text: "Reservation cancelled. Seats are available again." });
      setActiveBooking(null);
      await refreshBookings();
      const targetShowId = selectedShowId;
      if (targetShowId !== null) {
        await loadShowSeats(targetShowId, true);
        setBookingStep("seats");
      } else {
        setBookingStep("shows");
      }
    } catch (err) {
      setBanner({ kind: "error", text: err instanceof Error ? err.message : "Cancel failed." });
    }
  };

  const handleOpenCancelModal = async (booking: Booking) => {
    setCancelTargetBooking(booking);
    setCancelPreview(null);
    setCancelError(null);
    setCancelLoading(true);
    try {
      const preview = await api.getCancellationPreview(booking.id);
      setCancelPreview(preview);
    } catch (err) {
      setCancelError(err instanceof Error ? err.message : "Could not load cancellation terms.");
    } finally {
      setCancelLoading(false);
    }
  };

  const handleConfirmCancelTicket = async (bookingId: string, acceptedTerms: boolean) => {
    setCancelError(null);
    try {
      const cancelled = await api.cancelTicket(bookingId, acceptedTerms);
      setCancelTargetBooking(null);
      setCancelPreview(null);
      await refreshBookings();
      const refreshedShows = await api.listShows();
      setAllShows(refreshedShows);
      if (activeBooking?.id === cancelled.id) {
        setActiveBooking(cancelled);
      }
      if (selectedShowId === cancelled.show_id) {
        await loadShowSeats(cancelled.show_id, true);
      }
      const seatNames = cancelled.seats.map((s) => s.label).join(", ");
      setBanner({
        kind: "success",
        text: `Ticket cancelled (${cancelled.deduction_percent ?? 0}% fee). Refund of ${formatINR(
          cancelled.refund_paise ?? 0
        )} initiated — seats ${seatNames} are now free.`,
      });
    } catch (err) {
      setCancelError(err instanceof Error ? err.message : "Could not cancel ticket.");
    }
  };

  const handleCompletePayment = async (bookingId: string, idempotencyKey: string) => {
    try {
      const payRes = await api.payBooking({
        bookingId,
        idempotencyKey,
        outcome: "succeed",
      });
      const updatedList = await api.listBookings();
      setAllUserBookings(updatedList);
      const updated = updatedList.find((b) => b.id === bookingId) ?? null;
      if (updated) setActiveBooking(updated);
      setBanner({
        kind: "success",
        text: payRes.replayed
          ? "Payment was already processed — no duplicate charge was made."
          : `Payment of ${formatINR(payRes.amount_paise)} confirmed! Enjoy the show.`,
      });
      return updated;
    } catch (err) {
      setBanner({ kind: "error", text: err instanceof Error ? err.message : "Payment failed." });
      return null;
    }
  };

  const currentSeats = seatMap?.seats ?? [];
  const selectedSeatObjects = currentSeats.filter((s) => selectedSeatIds.includes(s.id));
  const selectedTotalPaise = selectedSeatObjects.reduce((sum, s) => sum + s.price_paise, 0);
  const isHandlerRole = user !== null && user.role !== "CUSTOMER";
  const canBook = user === null || user.role === "CUSTOMER";
  const waitingRoomBlocked = Boolean(waitingRoom?.waiting_room_enabled && !waitingRoom?.admitted);
  const activeShowObj =
    allShows.find((s) => s.id === (activeBooking?.show_id ?? selectedShowId)) ?? seatMap?.show ?? null;

  return (
    <div className="app-shell">
      <Header
        user={user}
        activeView={activeView}
        onChangeView={(view) => {
          setActiveView(view);
          if (view === "booking") setBookingStep("city");
        }}
        onOpenAuth={() => setAuthModalOpen(true)}
        onLogout={handleLogout}
      />

      <main className="container">
        {banner && (
          <div className={`toast-banner toast-${banner.kind}`}>
            <span>{banner.text}</span>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setBanner(null)}
            >
              Dismiss
            </button>
          </div>
        )}

        {activeView === "booking" && bookingStep === "city" && (
          <CityLanding
            cities={cities}
            allShows={allShows}
            onSelectCity={handleSelectCity}
          />
        )}

        {activeView === "booking" && bookingStep === "domains" && (
          <DomainLanding
            allShows={allShows}
            activeCity={activeCity}
            onSelectDomain={handleSelectDomain}
            onBackToCity={() => setBookingStep("city")}
            onSelectShow={handleOpenShowSeats}
          />
        )}

        {activeView === "booking" && bookingStep === "shows" && (
          <ShowSelector
            shows={filteredShows}
            allShows={allShows}
            selectedShowId={null}
            onSelectShow={handleOpenShowSeats}
            onBackToDomains={() => setBookingStep("domains")}
            onBackToCity={() => setBookingStep("city")}
            activeDomain={activeDomain}
            onChangeDomain={(dom) => {
              setActiveDomain(dom);
              setActiveExactTime("ALL");
            }}
            activeCity={activeCity}
            onChangeCity={(c) => {
              setActiveCity(c);
              setActiveExactTime("ALL");
            }}
            activeDate={activeDate}
            onChangeDate={(dt) => {
              setActiveDate(dt);
              setActiveExactTime("ALL");
            }}
            activeTimeBucket={activeTimeBucket}
            onChangeTimeBucket={setActiveTimeBucket}
            activeExactTime={activeExactTime}
            onChangeExactTime={setActiveExactTime}
            activeLanguage={activeLanguage}
            onChangeLanguage={setActiveLanguage}
            cities={cities}
          />
        )}

        {activeView === "booking" && bookingStep === "seats" && selectedShowId !== null && (
          <div>
            <div className="subpage-header">
              <button
                type="button"
                className="back-btn"
                onClick={() => {
                  setSelectedSeatIds([]);
                  setBookingStep("shows");
                }}
              >
                <ArrowLeft size={14} /> Back to Shows
              </button>
            </div>

            {seatMap && (
              <div className="show-hero-strip">
                <div>
                  <h2 style={{ margin: "0 0 4px", fontSize: 18 }}>
                    {seatMap.show.title}
                    {selectedShowLanguage !== "ALL" ? ` · ${selectedShowLanguage}` : ""}
                  </h2>
                  <div style={{ fontSize: 12.5, color: "var(--ink-secondary)" }}>
                    <MapPin size={12} style={{ verticalAlign: "-2px", marginRight: 4 }} />
                    {seatMap.show.venue} ·{" "}
                    <Calendar size={12} style={{ verticalAlign: "-2px", marginRight: 4 }} />
                    {new Date(seatMap.show.starts_at).toLocaleString("en-IN", {
                      dateStyle: "medium",
                      timeStyle: "short",
                    })}
                  </div>
                </div>
                <span className="pill pill-emerald">
                  {seatMap.show.available_count} Seats Available
                </span>
              </div>
            )}

            {availableShowLanguages.length > 1 && (
              <div className="theaters-matrix" role="group" aria-label="Choose show language">
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: "var(--ink-secondary)" }}>
                    <Globe size={13} style={{ verticalAlign: "-2px", marginRight: 5, color: "var(--brand)" }} />
                    Choose Language:
                  </span>
                  <button
                    type="button"
                    className={`domain-pill ${selectedShowLanguage === "ALL" ? "active" : ""}`}
                    onClick={() => setSelectedShowLanguage("ALL")}
                  >
                    All Languages
                  </button>
                  {availableShowLanguages.map((lang) => (
                    <button
                      key={lang}
                      type="button"
                      className={`domain-pill ${selectedShowLanguage === lang ? "active" : ""}`}
                      onClick={() => {
                        setSelectedShowLanguage(lang);
                        const curr = allShows.find((s) => s.id === selectedShowId);
                        if (!curr || !showSupportsLanguage(curr.format_tag, lang)) {
                          const matchSlot = siblingShows.find((s) =>
                            showSupportsLanguage(s.format_tag, lang)
                          );
                          if (matchSlot) {
                            setSelectedShowId(matchSlot.id);
                            setSelectedSeatIds([]);
                          }
                        }
                      }}
                    >
                      {lang}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {siblingGroupedByDate.length > 0 && siblingShows.length > 1 && (
              <div className="theaters-matrix" role="group" aria-label="Theaters, dates, and showtimes">
                <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: "var(--ink-secondary)", whiteSpace: "nowrap" }}>
                    <Calendar size={13} style={{ verticalAlign: "-2px", marginRight: 5 }} />
                    Select Date ({siblingGroupedByDate.length}):
                  </span>
                  <div className="date-strip" style={{ marginTop: 0, flex: 1 }}>
                    {siblingGroupedByDate.map((grp) => (
                      <button
                        key={grp.dateKey}
                        type="button"
                        className={`date-chip ${grp.dateKey === activeSlotDateKey ? "active" : ""}`}
                        onClick={() => {
                          const firstVenueSlot = grp.venues[0]?.slots[0];
                          if (firstVenueSlot) {
                            setSelectedShowId(firstVenueSlot.id);
                            setSelectedSeatIds([]);
                          }
                        }}
                      >
                        <span className="date-chip-day">{grp.day}</span>
                        <span className="date-chip-num">{grp.label}</span>
                      </button>
                    ))}
                  </div>
                </div>

                {activeDateVenues.map((venueGroup) => {
                  const firstSlot = venueGroup.slots[0];
                  return (
                    <div key={venueGroup.venueName} className="theater-row">
                      <div>
                        <div className="theater-name">{venueGroup.venueName}</div>
                        <div className="theater-meta">
                          {firstSlot.category} · {firstSlot.format_tag}
                        </div>
                      </div>
                      <div className="showtime-pills">
                        {venueGroup.slots.map((slot) => {
                          const ratio =
                            slot.total_count > 0 ? slot.available_count / slot.total_count : 1;
                          const availClass =
                            ratio <= 0.15 ? "low" : ratio <= 0.5 ? "filling" : "";
                          return (
                            <button
                              key={slot.id}
                              type="button"
                              className={`time-slot-btn ${availClass} ${
                                slot.id === selectedShowId ? "active" : ""
                              }`}
                              onClick={() => {
                                setSelectedShowId(slot.id);
                                setSelectedSeatIds([]);
                              }}
                            >
                              <span className="time-slot-main">
                                {new Date(slot.starts_at).toLocaleTimeString("en-IN", {
                                  hour: "numeric",
                                  minute: "2-digit",
                                })}
                              </span>
                              <span className="time-slot-sub">
                                {formatINR(slot.min_price_paise)} · {slot.available_count} free
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {seatMap && (
              <WaitingRoomBanner
                show={seatMap.show}
                status={waitingRoom}
                isAuthenticated={user !== null}
              />
            )}

            <SeatMap
              seatMap={seatMap}
              activeUsername={user?.username ?? null}
              selectedSeatIds={selectedSeatIds}
              onToggleSeat={handleToggleSeat}
              onRefreshMap={(bypass) => loadShowSeats(selectedShowId, bypass)}
              disabled={waitingRoomBlocked || isHandlerRole}
            />

            {selectedSeatObjects.length > 0 && (
              <div className="sticky-seat-bar">
                <div>
                  <div style={{ fontSize: 13.5, fontWeight: 700 }}>
                    {selectedSeatObjects.length} Seat(s):{" "}
                    {selectedSeatObjects.map((s) => s.label).join(", ")}
                  </div>
                  <div style={{ fontSize: 12, color: "var(--ink-muted)" }}>
                    Total: <strong>{formatINR(selectedTotalPaise)}</strong> · Reserved for 5
                    minutes once you proceed
                  </div>
                </div>

                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!canBook || holding}
                  onClick={handleProceedToPayment}
                >
                  <Lock size={14} />
                  {!user
                    ? `Sign In & Pay · ${formatINR(selectedTotalPaise)}`
                    : !canBook
                    ? "View-Only Account"
                    : holding
                    ? "Reserving Seats..."
                    : `Proceed to Payment · ${formatINR(selectedTotalPaise)}`}
                </button>
              </div>
            )}
          </div>
        )}

        {activeView === "booking" && bookingStep === "payment" && activeBooking && (
          <CheckoutPage
            booking={activeBooking}
            show={activeShowObj}
            preferredLanguage={selectedShowLanguage === "ALL" ? null : selectedShowLanguage}
            onBackToSeats={() => {
              setSelectedShowId(activeBooking.show_id);
              setBookingStep("seats");
            }}
            onBackToShows={() => {
              setActiveBooking(null);
              setBookingStep("city");
            }}
            onCancelReservation={handleCancelReservation}
            onRequestCancelConfirmed={handleOpenCancelModal}
            onCompletePayment={handleCompletePayment}
          />
        )}

        {activeView === "tickets" && (
          <MyTicketsPage
            bookings={allUserBookings}
            shows={allShows}
            onResumePayment={(b) => {
              setSelectedShowId(b.show_id);
              setActiveBooking(b);
              setActiveView("booking");
              setBookingStep("payment");
            }}
            onCancelBooking={handleCancelReservation}
            onRequestCancelConfirmed={handleOpenCancelModal}
            onExploreEvents={() => {
              setActiveView("booking");
              setBookingStep("shows");
            }}
          />
        )}

        {activeView === "audit" && (
          <AuditCenter user={user} shows={allShows} onOpenAuth={() => setAuthModalOpen(true)} />
        )}

        {activeView === "admin" && (
          <AdminConsole
            user={user}
            shows={allShows}
            onRefreshParent={async () => {
              const s = await api.listShows();
              setAllShows(s);
              if (selectedShowId !== null) await loadShowSeats(selectedShowId, true);
            }}
            onOpenAuth={() => setAuthModalOpen(true)}
          />
        )}
      </main>

      <footer className="site-footer">
        <div className="site-footer-inner">
          <div>
            <div className="site-footer-brand">AVENUE</div>
            <div className="site-footer-tagline">DISCOVER MORE. EXPERIENCE MORE.</div>
          </div>
          <div className="site-footer-sub">
            <div>Your city. Your experiences.</div>
            <div>Movies · Events · Experiences</div>
          </div>
          <div className="site-footer-copy">© {new Date().getFullYear()} AVENUE</div>
        </div>
      </footer>

      <AuthModal
        open={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        onLogin={handleLogin}
        onRegister={handleRegister}
        onOAuthComplete={handleOAuthComplete}
      />

      <CancelTicketModal
        open={cancelTargetBooking !== null}
        booking={cancelTargetBooking}
        preview={cancelPreview}
        loading={cancelLoading}
        error={cancelError}
        onClose={() => {
          setCancelTargetBooking(null);
          setCancelPreview(null);
          setCancelError(null);
        }}
        onConfirmCancel={handleConfirmCancelTicket}
      />
    </div>
  );
}

export default App;
