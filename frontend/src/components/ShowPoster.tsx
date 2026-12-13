import { useEffect, useState } from "react";
import { Film, Mic2, Music2, Trophy } from "lucide-react";
import { api } from "../api";

type PosterMap = Awaited<ReturnType<typeof api.getPosters>>;

const ICONS: Record<string, typeof Film> = {
  MOVIES: Film,
  CONCERTS: Music2,
  SPORTS: Trophy,
  COMEDY: Mic2,
};

// One shared request for every card on the page, repeated after a few minutes.
const MAX_AGE_MS = 5 * 60 * 1000;
let cached: { at: number; promise: Promise<PosterMap> } | null = null;

function loadPosters(): Promise<PosterMap> {
  if (!cached || Date.now() - cached.at > MAX_AGE_MS) {
    cached = { at: Date.now(), promise: api.getPosters().catch(() => ({})) };
  }
  return cached.promise;
}

function findPoster(posters: PosterMap, title: string): PosterMap[string] | null {
  const key = title.toLowerCase().split(/\s+/).join(" ").trim();
  if (posters[key]) return posters[key];
  // Same film listed with its subtitle, e.g. "Maatrubhumi" -> "Maatrubhumi: May War ..."
  const withSubtitle = Object.keys(posters).filter((k) => k.startsWith(`${key}:`));
  return withSubtitle.length === 1 ? posters[withSubtitle[0]] : null;
}

interface ShowPosterProps {
  title: string;
  domain: string;
  /** Prefer landscape artwork, for the full-width banner. */
  wide?: boolean;
}

/** Official artwork when there is some, otherwise a plain tinted tile with a category icon. */
export function ShowPoster({ title, domain, wide = false }: ShowPosterProps) {
  const [posters, setPosters] = useState<PosterMap>({});
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    loadPosters().then((p) => active && setPosters(p));
    return () => {
      active = false;
    };
  }, [title]);

  const poster = findPoster(posters, title);
  const url = (wide && poster?.horizontal) || poster?.vertical;
  if (url && url !== failedUrl) {
    return (
      <>
        {/* Blurred copy fills any space left around the whole, uncropped picture. */}
        <span className="poster-backdrop" aria-hidden="true">
          <img src={url} alt="" loading="lazy" referrerPolicy="no-referrer" />
        </span>
        <img
          className="poster-img"
          src={url}
          alt=""
          loading="lazy"
          referrerPolicy="no-referrer"
          onError={() => setFailedUrl(url)}
        />
      </>
    );
  }
  const Icon = ICONS[domain] ?? Film;
  return (
    <span className="poster-simple" aria-hidden="true">
      <Icon size={44} strokeWidth={1.25} />
    </span>
  );
}
