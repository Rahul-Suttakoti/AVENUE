import { ArrowRight, Film, Mic2, Music2, Sparkles, Trophy } from "lucide-react";
import type { AuthUser, ShowsOverview } from "../types";

interface WelcomePageProps {
  overview: ShowsOverview | null;
  user: AuthUser | null;
  onGetStarted: () => void;
  onContinue: () => void;
}

const DOMAIN_META: Record<string, { label: string; icon: typeof Film }> = {
  MOVIES: { label: "Movies", icon: Film },
  CONCERTS: { label: "Concerts", icon: Music2 },
  SPORTS: { label: "Sports", icon: Trophy },
  COMEDY: { label: "Comedy & Theatre", icon: Mic2 },
};

export function WelcomePage({ overview, user, onGetStarted, onContinue }: WelcomePageProps) {
  const domainCard = (id: string, i: number) => {
    const meta = DOMAIN_META[id];
    const Icon = meta.icon;
    return (
      <div className={`welcome-domain domain-${id}`} style={{ animationDelay: `${i * 80}ms` }}>
        <Icon size={26} />
        <span>{meta.label}</span>
      </div>
    );
  };

  return (
    <div className="welcome">
      <div className="welcome-nav">
        <div className="wordmark">
          AVENUE<span className="wordmark-dot" aria-hidden="true" />
        </div>
        {user && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={onContinue}>
            Continue as {user.display_name} <ArrowRight size={14} />
          </button>
        )}
      </div>

      <section className="welcome-hero">
        <div className="welcome-side welcome-side-left">
          {domainCard("MOVIES", 0)}
          {domainCard("CONCERTS", 1)}
        </div>
        <div className="welcome-copy">
          <span className="sticker sticker-lime">
            <Sparkles size={13} /> Your city, live tonight
          </span>
          <h1 className="welcome-title">
            <span>Discover</span>
            <span className="outline">more.</span>
            <span>Experience</span>
            <span className="highlight">more.</span>
          </h1>
          <p className="welcome-sub">
            Your city. Your experiences. Pick a seat for the film, the gig, the match or the
            stand-up set everyone will be talking about tomorrow.
          </p>
          <div className="welcome-cta">
            {user ? (
              <button type="button" className="btn btn-primary btn-xl" onClick={onContinue}>
                Let's go <ArrowRight size={18} />
              </button>
            ) : (
              <button type="button" className="btn btn-primary btn-xl" onClick={onGetStarted}>
                Get started <ArrowRight size={18} />
              </button>
            )}
          </div>
          <div className="welcome-stats">
            <div>
              <strong>{overview?.experiences ?? "–"}</strong>
              <span>experiences</span>
            </div>
            <div>
              <strong>{overview ? Object.keys(overview.cities).length : "–"}</strong>
              <span>cities</span>
            </div>
            <div>
              <strong>{overview?.venues ?? "–"}</strong>
              <span>venues</span>
            </div>
          </div>
        </div>

        <div className="welcome-side welcome-side-right">
          {domainCard("SPORTS", 2)}
          {domainCard("COMEDY", 3)}
        </div>
      </section>
    </div>
  );
}
