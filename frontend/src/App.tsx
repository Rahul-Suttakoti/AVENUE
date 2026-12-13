import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Calendar, Globe, Lock, MapPin, Search } from "lucide-react";
import { api, formatINR, getStoredToken, setStoredToken } from "./api";
import { PAN_INDIA_CITIES } from "./cities";
import { AdminConsole } from "./components/AdminConsole";
import { AuditCenter } from "./components/AuditCenter";
import { AuthModal } from "./components/AuthModal";
import { AuthPage } from "./components/AuthPage";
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
import { ScrollStrip } from "./components/ScrollStrip";
import { ShowPoster } from "./components/ShowPoster";
import { WaitingRoomBanner } from "./components/WaitingRoomBanner";
import { WelcomePage } from "./components/WelcomePage";
import { extractLanguages, showSupportsLanguage } from "./languages";
import { LiveBadge, useLiveStream, useThrottled } from "./live";
import type {
  AuthUser,
  Booking,
  CancellationPreview,
  Seat,
  SeatMapResponse,
  ShowSummary,
  ShowsOverview,
  WaitingRoomStatus,
} from "./types";

type BookingStep = "welcome" | "auth" | "city" | "domains" | "shows" | "showtimes" | "seats" | "payment";

// Show the theatre search once the list is too long to scan.
const VENUE_SEARCH_MIN = 6;

const LIST_STEPS: BookingStep[] = ["domains", "shows", "showtimes"];
const NO_SHOWS: ShowSummary[] = [];

export function App() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [activeView, setActiveView] = useState<AppView>("booking");
  const [bookingStep, setBookingStep] = useState<BookingStep>("welcome");

  const [overview, setOverview] = useState<ShowsOverview | null>(null);
  // Listings are loaded for one city at a time; `scope` says which ones these are.
  const [loaded, setLoaded] = useState<{ scope: string; shows: ShowSummary[]; at: number } | null>(
    null
  );
  const [ticketShows, setTicketShows] = useState<ShowSummary[]>([]);
  const [seatsUpdatedAt, setSeatsUpdatedAt] = useState(0);
  const [activityTick, setActivityTick] = useState(0);
  const [clock, setClock] = useState(() => Date.now());
  const [activeDomain, setActiveDomain] = useState<DomainFilter>("MOVIES");
  const [activeCity, setActiveCity] = useState<string>("ALL");
  const [activeDate, setActiveDate] = useState<string>("ALL");
  const [activeTimeBucket, setActiveTimeBucket] = useState<TimeBucket>("ALL");
  const [activeExactTime, setActiveExactTime] = useState<string>("ALL");
  const [activeLanguage, setActiveLanguage] = useState<string>("ALL");
  const [selectedShowLanguage, setSelectedShowLanguage] = useState<string>("ALL");
  const [selectedShowId, setSelectedShowId] = useState<number | null>(null);
  // The event being booked. Kept apart from the showtime, which drops off the list once it starts.
  const [selectedEvent, setSelectedEvent] = useState<ShowSummary | null>(null);
  // Lets a slow seat response for a previously opened showtime be recognised and dropped.
  const selectedShowIdRef = useRef(selectedShowId);
  selectedShowIdRef.current = selectedShowId;
  const seatRequest = useRef(0);
  const seatApplied = useRef(0);
  // Date being browsed on the showtimes page, and whether a time there has been picked yet.
  const [showtimesDate, setShowtimesDate] = useState<string | null>(null);
  const [timePicked, setTimePicked] = useState(false);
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

  const scope = useMemo<{ domain?: string; city?: string } | null>(() => {
    if (activeView === "admin" || activeView === "audit") return {};
    if (activeView !== "booking") return null;
    if (bookingStep === "welcome" || bookingStep === "auth" || bookingStep === "city") return null;
    if (activeCity !== "ALL") return { city: activeCity };
    return bookingStep === "domains" ? {} : { domain: activeDomain };
  }, [activeView, bookingStep, activeCity, activeDomain]);
  const scopeKey = scope ? `${scope.city ?? "*"}/${scope.domain ?? "*"}` : null;
  const scopeKeyRef = useRef(scopeKey);
  scopeKeyRef.current = scopeKey;

  useEffect(() => {
    const id = window.setInterval(() => setClock(Date.now()), 10_000);
    return () => window.clearInterval(id);
  }, []);

  // Anything that has started leaves the lists straight away, without waiting for a refresh.
  const listReady = loaded !== null && loaded.scope === scopeKey;
  const allShows = useMemo(
    () =>
      listReady ? loaded.shows.filter((s) => new Date(s.starts_at).getTime() > clock) : NO_SHOWS,
    [listReady, loaded, clock]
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
    if (!selectedEvent) return [];
    return allShows.filter(
      (s) =>
        s.title === selectedEvent.title &&
        s.city === selectedEvent.city &&
        s.domain === selectedEvent.domain
    );
  }, [allShows, selectedEvent]);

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
    const listed = siblingGroupedByDate.some((g) => g.dateKey === showtimesDate);
    return listed ? showtimesDate : siblingGroupedByDate[0]?.dateKey ?? null;
  }, [siblingGroupedByDate, showtimesDate]);

  const activeDateVenues = useMemo(() => {
    if (!activeSlotDateKey) return [];
    return siblingGroupedByDate.find((g) => g.dateKey === activeSlotDateKey)?.venues ?? [];
  }, [siblingGroupedByDate, activeSlotDateKey]);

  const [venueQuery, setVenueQuery] = useState("");
  const visibleDateVenues = useMemo(() => {
    const q = venueQuery.trim().toLowerCase();
    if (!q || activeDateVenues.length <= VENUE_SEARCH_MIN) return activeDateVenues;
    return activeDateVenues.filter((v) => v.venueName.toLowerCase().includes(q));
  }, [activeDateVenues, venueQuery]);

  const cities = useMemo(
    () =>
      Array.from(new Set([...PAN_INDIA_CITIES, ...Object.keys(overview?.cities ?? {})])).sort((a, b) =>
        a.localeCompare(b)
      ),
    [overview]
  );

  const refreshOverview = useCallback(async () => setOverview(await api.getOverview()), []);

  const refreshShows = useCallback(async () => {
    if (scope === null || scopeKey === null) return;
    const shows = await api.listShows(scope);
    if (scopeKeyRef.current !== scopeKey) return; // Moved on to another city meanwhile.
    setLoaded({ scope: scopeKey, shows, at: Date.now() });
  }, [scope, scopeKey]);

  useEffect(() => {
    (async () => {
      try {
        await refreshOverview();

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
    setActiveBooking((prev) => (prev && list.find((b) => b.id === prev.id)) ?? prev);
  }, [user]);

  // Tickets can be for any city or a past date, so their shows are looked up by number.
  const ticketShowIds = useMemo(
    () => Array.from(new Set(allUserBookings.map((b) => b.show_id))).sort((a, b) => a - b).join(","),
    [allUserBookings]
  );
  useEffect(() => {
    if (!ticketShowIds) {
      setTicketShows([]);
      return;
    }
    api
      .listShowsByIds(ticketShowIds.split(",").map(Number).slice(-200))
      .then(setTicketShows)
      .catch(() => {});
  }, [ticketShowIds]);

  const loadShowSeats = useCallback(
    async (showId: number, bypassCache = false) => {
      const request = ++seatRequest.current;
      const mapRes = await api.getSeatMap(showId, bypassCache);
      // Skip answers for another showtime, or older than one already on screen.
      if (selectedShowIdRef.current !== showId || request < seatApplied.current) return;
      seatApplied.current = request;
      setSeatMap(mapRes);
      setSeatsUpdatedAt(Date.now());

      if (user) {
        if (user.role === "CUSTOMER") {
          const [wrRes] = await Promise.all([api.joinWaitingRoom(showId), refreshBookings()]);
          if (selectedShowIdRef.current === showId) setWaitingRoom(wrRes);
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

  const reportLoadError = (err: unknown) =>
    setBanner({
      kind: "error",
      text: err instanceof Error ? err.message : "Could not load upcoming events.",
    });

  // Live updates: the server says what changed and the page re-reads just that.
  const showsListed =
    activeView === "admin" ||
    activeView === "audit" ||
    (activeView === "booking" && LIST_STEPS.includes(bookingStep));
  const refreshListsSoon = useThrottled(() => {
    refreshOverview().catch(() => {});
    if (showsListed) refreshShows().catch(() => {});
  }, 5000);
  const refreshOverviewSoon = useThrottled(() => {
    refreshOverview().catch(() => {});
  }, 15_000);
  const refreshBookingsSoon = useThrottled(() => {
    refreshBookings().catch(() => {});
  }, 1000);
  const refreshActivitySoon = useThrottled(() => setActivityTick((n) => n + 1), 2000);

  const live = useLiveStream((message) => {
    // Cinemas are imported city by city: don't re-read this city's list for another one.
    if (message.type === "shows" && message.city && message.city !== scope?.city) {
      refreshOverviewSoon();
      return;
    }
    refreshListsSoon();
    refreshActivitySoon();
    if (message.type === "shows") return;
    refreshBookingsSoon();
    if (
      bookingStep === "seats" &&
      selectedShowId !== null &&
      (message.type === "resync" || message.show_id === selectedShowId)
    ) {
      loadShowSeats(selectedShowId, true).catch(() => {});
    }
  });

  // Load the lists whenever a page that shows them opens or its city changes.
  useEffect(() => {
    if (showsListed) refreshShows().catch(reportLoadError);
  }, [showsListed, bookingStep, refreshShows]);

  useEffect(() => {
    if (bookingStep === "welcome" || bookingStep === "city") refreshOverview().catch(() => {});
  }, [bookingStep, refreshOverview]);

  // Safety net: a slow poll while live, a quicker one when the live connection is down.
  useEffect(() => {
    const id = window.setInterval(
      () => {
        if (!document.hidden) refreshListsSoon();
      },
      live ? 300_000 : 10_000
    );
    return () => window.clearInterval(id);
  }, [live, refreshListsSoon]);

  // Someone else took a seat that was picked here: unpick it and say so.
  useEffect(() => {
    if (!seatMap || holding || bookingStep !== "seats") return;
    const taken = seatMap.seats.filter(
      (s) => selectedSeatIds.includes(s.id) && s.status !== "AVAILABLE"
    );
    if (taken.length === 0) return;
    setSelectedSeatIds((prev) => prev.filter((id) => !taken.some((s) => s.id === id)));
    setBanner({
      kind: "info",
      text: `${taken.map((s) => s.label).join(", ")} ${
        taken.length === 1 ? "was" : "were"
      } just taken by someone else. Please pick another seat.`,
    });
  }, [seatMap, selectedSeatIds, holding, bookingStep]);

  useEffect(() => {
    if (bookingStep !== "payment" || activeBooking?.status !== "EXPIRED") return;
    setSelectedShowId(activeBooking.show_id);
    setActiveBooking(null);
    setBookingStep("seats");
    setBanner({
      kind: "info",
      text: "Your 5-minute hold ended, so the seats were released. Please pick them again.",
    });
  }, [bookingStep, activeBooking]);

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

  // Every step is its own page, so each one opens at the top.
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [activeView, bookingStep]);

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
    setSelectedEvent(targetObj ?? null);
    setSelectedSeatIds([]);
    setSeatMap(null);
    setBanner(null);
    setShowtimesDate(targetObj ? toLocalDateKey(targetObj.starts_at) : null);
    setTimePicked(false);
    setVenueQuery("");
    setBookingStep("showtimes");
  };

  const handlePickTime = (slot: ShowSummary) => {
    if (slot.id !== selectedShowId) {
      setSeatMap(null);
      setWaitingRoom(null);
    }
    setSelectedShowId(slot.id);
    setShowtimesDate(toLocalDateKey(slot.starts_at));
    setTimePicked(true);
    setSelectedSeatIds([]);
    setBanner(null);
    setBookingStep("seats");
  };

  // Also reached from a resumed payment, where the showtimes page was never opened.
  const handleChangeTime = () => {
    const current = allShows.find((s) => s.id === selectedShowId) ?? seatMap?.show;
    if (current) {
      setShowtimesDate(toLocalDateKey(current.starts_at));
      setSelectedEvent(current);
      // Resumed from My Tickets: browse the city and category that show is in.
      if (activeCity !== "ALL" && activeCity !== current.city) setActiveCity(current.city);
      if (activeDomain !== "ALL" && activeDomain !== current.domain) setActiveDomain(current.domain);
    }
    setTimePicked(true);
    setSelectedSeatIds([]);
    setBanner(null);
    setBookingStep(current ? "showtimes" : "shows");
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
    setBookingStep((step) => (step === "welcome" || step === "auth" ? "city" : step));
    setBanner({
      kind: "success",
      text: `Signed in! Welcome to AVENUE, ${res.user.display_name}.`,
    });
  };

  // Handle external OAuth redirect callback (/oauth-callback/google?code=...&state=...)
  useEffect(() => {
    const match = window.location.pathname.match(/^\/oauth-callback\/(google)$/);
    if (!match) return;
    const provider = match[1] as "google";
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
    setBookingStep("welcome");
    setBanner(null);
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
    ticketShows.find((s) => s.id === activeBooking?.show_id) ??
    allShows.find((s) => s.id === (activeBooking?.show_id ?? selectedShowId)) ??
    seatMap?.show ??
    null;

  const isIntroStep = activeView === "booking" && (bookingStep === "welcome" || bookingStep === "auth");

  if (isIntroStep) {
    return (
      <div className="app-shell intro-shell">
        {bookingStep === "welcome" ? (
          <WelcomePage
            overview={overview}
            user={user}
            onGetStarted={() => setBookingStep("auth")}
            onContinue={() => setBookingStep("city")}
          />
        ) : (
          <AuthPage
            initialMode="register"
            onBack={() => setBookingStep("welcome")}
            onSkip={() => setBookingStep("city")}
            onDone={() => {
              setActiveView("booking");
              setBookingStep("city");
            }}
            onLogin={handleLogin}
            onRegister={handleRegister}
            onOAuthComplete={handleOAuthComplete}
          />
        )}
      </div>
    );
  }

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
            overview={overview}
            onSelectCity={handleSelectCity}
          />
        )}

        {activeView === "booking" && LIST_STEPS.includes(bookingStep) && !listReady && (
          <div className="card list-loading" role="status">
            Loading what's on{activeCity === "ALL" ? "" : ` in ${activeCity}`}...
          </div>
        )}

        {activeView === "booking" && bookingStep === "domains" && listReady && (
          <DomainLanding
            allShows={allShows}
            activeCity={activeCity}
            liveBadge={<LiveBadge connected={live} updatedAt={loaded?.at ?? 0} />}
            onSelectDomain={handleSelectDomain}
            onBackToCity={() => setBookingStep("city")}
          />
        )}

        {activeView === "booking" && bookingStep === "shows" && listReady && (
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
            onChangeCity={handleSelectCity}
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
            overview={overview}
            liveBadge={<LiveBadge connected={live} updatedAt={loaded?.at ?? 0} />}
          />
        )}

        {activeView === "booking" && bookingStep === "showtimes" && listReady && (
          <div>
            <div className="subpage-header">
              <button type="button" className="back-btn" onClick={() => setBookingStep("shows")}>
                <ArrowLeft size={14} /> Back to Shows
              </button>
              <LiveBadge connected={live} updatedAt={loaded?.at ?? 0} />
            </div>

            {siblingShows.length === 0 && (
              <div className="theaters-matrix">
                <p className="show-meta">This show has no upcoming times. Please pick another.</p>
              </div>
            )}

            {siblingShows.length > 0 && (
              <div className="show-hero-strip showtimes-header">
                <div className={`showtimes-poster domain-${siblingShows[0].domain}`}>
                  <ShowPoster title={siblingShows[0].title} domain={siblingShows[0].domain} />
                </div>
                <div>
                  <h2>{siblingShows[0].title}</h2>
                  <div className="show-meta">
                    {siblingShows[0].category} · {siblingShows[0].city}
                  </div>
                  <p className="showtimes-hint">Pick a date, then a time to choose your seats.</p>
                </div>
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
                      onClick={() => setSelectedShowLanguage(lang)}
                    >
                      {lang}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {siblingGroupedByDate.length > 0 && (
              <div className="theaters-matrix" role="group" aria-label="Theaters, dates, and showtimes">
                <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: "var(--ink-secondary)", whiteSpace: "nowrap" }}>
                    <Calendar size={13} style={{ verticalAlign: "-2px", marginRight: 5 }} />
                    Select Date ({siblingGroupedByDate.length}):
                  </span>
                  <ScrollStrip label="Choose a date">
                    {siblingGroupedByDate.map((grp) => (
                      <button
                        key={grp.dateKey}
                        type="button"
                        className={`date-chip ${grp.dateKey === activeSlotDateKey ? "active" : ""}`}
                        onClick={() => setShowtimesDate(grp.dateKey)}
                      >
                        <span className="date-chip-day">{grp.day}</span>
                        <span className="date-chip-num">{grp.label}</span>
                      </button>
                    ))}
                  </ScrollStrip>
                </div>

                {activeDateVenues.length > VENUE_SEARCH_MIN && (
                  <div className="theater-tools">
                    <span>
                      {visibleDateVenues.length === activeDateVenues.length
                        ? `${activeDateVenues.length} venues`
                        : `${visibleDateVenues.length} of ${activeDateVenues.length} venues`}
                    </span>
                    <div className="search-pill">
                      <Search size={13} color="var(--ink-muted)" />
                      <input
                        type="search"
                        value={venueQuery}
                        onChange={(e) => setVenueQuery(e.target.value)}
                        placeholder="Find a theatre or area..."
                        aria-label="Find a theatre or area"
                      />
                    </div>
                  </div>
                )}
                <div className="theater-list">
                {visibleDateVenues.length === 0 && (
                  <p className="show-meta">No venue matches "{venueQuery.trim()}" on this date.</p>
                )}
                {visibleDateVenues.map((venueGroup) => {
                  const formats = Array.from(new Set(venueGroup.slots.map((s) => s.format_tag)));
                  return (
                    <div key={venueGroup.venueName} className="theater-row">
                      <div>
                        <div className="theater-name">{venueGroup.venueName}</div>
                        <div className="theater-meta">
                          {formats.join(" / ")}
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
                                timePicked && slot.id === selectedShowId ? "active" : ""
                              }`}
                              onClick={() => handlePickTime(slot)}
                            >
                              <span className="time-slot-main">
                                {new Date(slot.starts_at).toLocaleTimeString("en-IN", {
                                  hour: "numeric",
                                  minute: "2-digit",
                                })}
                              </span>
                              {formats.length > 1 && (
                                <span className="time-slot-sub">
                                  {slot.format_tag.split(" · ").slice(0, 2).join(" · ")}
                                </span>
                              )}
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
              </div>
            )}

          </div>
        )}

        {activeView === "booking" && bookingStep === "seats" && selectedShowId !== null && (
          <div>
            <div className="subpage-header">
              <button
                type="button"
                className="back-btn"
                onClick={handleChangeTime}
              >
                <ArrowLeft size={14} /> Change time or venue
              </button>
              <LiveBadge connected={live} updatedAt={seatsUpdatedAt} />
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
            shows={ticketShows}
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
              setBookingStep(activeCity === "ALL" ? "city" : "domains");
            }}
          />
        )}

        {activeView === "audit" && (
          <AuditCenter
            user={user}
            shows={allShows}
            activityTick={activityTick}
            onOpenAuth={() => setAuthModalOpen(true)} />
        )}

        {activeView === "admin" && (
          <AdminConsole
            user={user}
            shows={allShows}
            activityTick={activityTick}
            onRefreshParent={async () => {
              await Promise.all([refreshShows(), refreshOverview()]);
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
            <div>Movies · Events · Dining · Experiences</div>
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
