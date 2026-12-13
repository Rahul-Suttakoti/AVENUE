import {
  BookmarkCheck,
  ClipboardList,
  LogIn,
  LogOut,
  SlidersHorizontal,
  Ticket,
} from "lucide-react";
import type { AuthUser } from "../types";

export type AppView = "booking" | "tickets" | "audit" | "admin";

interface HeaderProps {
  user: AuthUser | null;
  activeView: AppView;
  onChangeView: (view: AppView) => void;
  onOpenAuth: () => void;
  onLogout: () => void;
}

function roleBadgeClass(role: AuthUser["role"]): string {
  if (role === "ADMIN") return "pill-rose";
  if (role === "AUDITOR") return "pill-amber";
  return "pill-blue";
}

export function Header({
  user,
  activeView,
  onChangeView,
  onOpenAuth,
  onLogout,
}: HeaderProps) {
  const canSeeTickets = user !== null && user.role === "CUSTOMER";
  const canSeeAudit = user !== null && (user.role === "AUDITOR" || user.role === "ADMIN");
  const canSeeAdmin = user !== null && user.role === "ADMIN";

  return (
    <header className="topbar">
      <div className="topbar-inner">
        <div className="brand-group">
          <div className="brand-logo" aria-hidden="true">
            <span className="brand-logo-letter">A</span>
          </div>
          <div>
            <h1 className="brand-title">AVENUE</h1>
            <p className="brand-subtitle">DISCOVER MORE. EXPERIENCE MORE.</p>
          </div>
        </div>

        <nav className="nav-tabs" aria-label="Main sections">
          <button
            type="button"
            className={`nav-tab ${activeView === "booking" ? "active" : ""}`}
            onClick={() => onChangeView("booking")}
          >
            <Ticket size={14} /> Explore Events
          </button>

          {canSeeTickets && (
            <button
              type="button"
              className={`nav-tab ${activeView === "tickets" ? "active" : ""}`}
              onClick={() => onChangeView("tickets")}
            >
              <BookmarkCheck size={14} /> My Tickets
            </button>
          )}

          {canSeeAudit && (
            <button
              type="button"
              className={`nav-tab ${activeView === "audit" ? "active" : ""}`}
              onClick={() => onChangeView("audit")}
            >
              <ClipboardList size={14} /> Activity History
            </button>
          )}

          {canSeeAdmin && (
            <button
              type="button"
              className={`nav-tab ${activeView === "admin" ? "active" : ""}`}
              onClick={() => onChangeView("admin")}
            >
              <SlidersHorizontal size={14} /> Organizer Portal
            </button>
          )}
        </nav>

        <div className="topbar-controls">
          {user ? (
            <>
              <span className={`pill ${roleBadgeClass(user.role)}`}>{user.display_name}</span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={onLogout}
                title="Sign out"
              >
                <LogOut size={13} /> Sign Out
              </button>
            </>
          ) : (
            <button type="button" className="btn btn-primary btn-sm" onClick={onOpenAuth}>
              <LogIn size={13} /> Sign In
            </button>
          )}
        </div>
      </div>
    </header>
  );
}
