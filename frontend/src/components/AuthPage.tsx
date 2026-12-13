import { ArrowLeft, Armchair, BellRing, Ticket, Zap } from "lucide-react";
import type { TokenResponse } from "../types";
import { AuthModal } from "./AuthModal";

interface AuthPageProps {
  initialMode: "login" | "register";
  onBack: () => void;
  onSkip: () => void;
  onDone: () => void;
  onLogin: (username: string, password: string) => Promise<void>;
  onRegister: (username: string, displayName: string, password: string) => Promise<void>;
  onOAuthComplete: (res: TokenResponse) => void;
}

export function AuthPage({
  initialMode,
  onBack,
  onSkip,
  onDone,
  onLogin,
  onRegister,
  onOAuthComplete,
}: AuthPageProps) {
  return (
    <div className="auth-page">
      <aside className="auth-aside">
        <button type="button" className="back-btn back-btn-light" onClick={onBack}>
          <ArrowLeft size={14} /> Back
        </button>
        <div className="wordmark wordmark-light">
          AVENUE<span className="wordmark-dot" aria-hidden="true" />
        </div>
        <h2 className="auth-aside-title">
          {initialMode === "register" ? "Grab your front-row pass." : "Good to see you again."}
        </h2>
        <ul className="auth-perks">
          <li>
            <span><Armchair size={16} /></span> Pick the exact seat and preview the view from it
          </li>
          <li>
            <span><Zap size={16} /></span> Seats held for you for 5 minutes while you pay
          </li>
          <li>
            <span><Ticket size={16} /></span> All your tickets in one place, cancel in two taps
          </li>
          <li>
            <span><BellRing size={16} /></span> Fair waiting rooms when the big shows drop
          </li>
        </ul>
        <div className="auth-aside-foot">DISCOVER MORE. EXPERIENCE MORE.</div>
      </aside>

      <div className="auth-main">
        <AuthModal
          key={initialMode}
          variant="page"
          initialMode={initialMode}
          open
          onClose={onDone}
          onLogin={onLogin}
          onRegister={onRegister}
          onOAuthComplete={onOAuthComplete}
        />
        <button type="button" className="link-btn auth-skip" onClick={onSkip}>
          Skip for now and browse as a guest
        </button>
      </div>
    </div>
  );
}
