import { useEffect, useState } from "react";
import { ArrowLeft, KeyRound, Mail, X } from "lucide-react";
import { api } from "../api";
import type { TokenResponse } from "../types";

interface AuthModalProps {
  open: boolean;
  onClose: () => void;
  onLogin: (username: string, password: string) => Promise<void>;
  onRegister: (username: string, displayName: string, password: string) => Promise<void>;
  onOAuthComplete: (res: TokenResponse) => void;
  /** "page" renders the form inline (full-page sign-in step) instead of as a popup. */
  variant?: "modal" | "page";
  initialMode?: "login" | "register";
}

type ModalMode = "login" | "register" | "forgot" | "oauth_consent";

// Hidden until the server says they work; kept so reopening the form doesn't make them flicker.
let knownOptions = { google: false, password_reset: false };

function GoogleIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
      <path
        fill="#EA4335"
        d="M12 10.2v3.9h5.4c-.2 1.2-1.4 3.6-5.4 3.6-3.3 0-6-2.7-6-6s2.7-6 6-6c1.9 0 3.1.8 3.8 1.5l2.6-2.5C16.8 3.2 14.6 2.2 12 2.2 6.6 2.2 2.2 6.6 2.2 12s4.4 9.8 9.8 9.8c5.7 0 9.4-4 9.4-9.6 0-.6-.1-1.2-.2-1.7H12z"
      />
    </svg>
  );
}

export function AuthModal({
  open,
  onClose,
  onLogin,
  onRegister,
  onOAuthComplete,
  variant = "modal",
  initialMode = "login",
}: AuthModalProps) {
  const isPage = variant === "page";
  const [mode, setMode] = useState<ModalMode>(initialMode);
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // Sign-up inputs are read-only until touched: Chrome ignores autocomplete="off" when it has
  // a saved login for the site, but never fills a read-only input.
  const [unlocked, setUnlocked] = useState(false);

  const [options, setOptions] = useState(knownOptions);

  // Password reset state
  const [resetCode, setResetCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [codeIssued, setCodeIssued] = useState(false);

  // OAuth state
  const [oauthState, setOauthState] = useState("");
  const [oauthEmail, setOauthEmail] = useState("");
  const [oauthName, setOauthName] = useState("");

  const clearFields = () => {
    setUsername("");
    setDisplayName("");
    setPassword("");
    setUnlocked(false);
  };

  // The popup stays mounted while closed, so it must not reopen with old values in it.
  useEffect(() => {
    if (!open) clearFields();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    let active = true;
    api
      .getAuthOptions()
      .then((res) => {
        knownOptions = res;
        if (active) setOptions(res);
      })
      .catch(() => {}); // Username and password still work without them.
    return () => {
      active = false;
    };
  }, [open]);

  if (!open && !isPage) return null;

  const resetMessages = () => {
    setError(null);
    setInfoMsg(null);
  };

  const switchMode = (next: "login" | "register") => {
    if (next === mode) return;
    clearFields();
    setMode(next);
    resetMessages();
  };

  const signingUp = mode === "register";
  const signupGuard = signingUp
    ? { readOnly: !unlocked, onFocus: () => setUnlocked(true), onPointerDown: () => setUnlocked(true) }
    : {};

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    resetMessages();
    setSubmitting(true);
    try {
      if (mode === "login") {
        await onLogin(username, password);
        onClose();
      } else if (mode === "register") {
        await onRegister(username, displayName, password);
        onClose();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign in.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleStartOAuth = async () => {
    resetMessages();
    setSubmitting(true);
    try {
      const start = await api.oauthStart("google");
      if (start.mode === "external" && start.authorize_url) {
        window.location.href = start.authorize_url;
        return;
      }
      setOauthState(start.state);
      setMode("oauth_consent");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start sign-in.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCompleteOAuth = async (e: React.FormEvent) => {
    e.preventDefault();
    resetMessages();
    setSubmitting(true);
    try {
      const res = await api.oauthCallback("google", {
        state: oauthState,
        email: oauthEmail,
        display_name: oauthName,
      });
      onOAuthComplete(res);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in could not be completed.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleRequestResetCode = async (e: React.FormEvent) => {
    e.preventDefault();
    resetMessages();
    setSubmitting(true);
    try {
      const res = await api.forgotPassword(username);
      setCodeIssued(true);
      setInfoMsg(
        res.dev_reset_code
          ? `${res.message} Verification code: ${res.dev_reset_code}`
          : res.message
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not request password reset.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmReset = async (e: React.FormEvent) => {
    e.preventDefault();
    resetMessages();
    setSubmitting(true);
    try {
      await api.resetPassword(username, resetCode, newPassword);
      setCodeIssued(false);
      setResetCode("");
      setNewPassword("");
      setPassword("");
      setMode("login");
      setInfoMsg("Password updated! Please sign in with your new password.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid or expired verification code.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthFrame isPage={isPage}>
        <div className="card-header" style={{ marginBottom: 12 }}>
          <h3 className="card-title">
            <KeyRound size={16} color="var(--brand)" />
            {mode === "login"
              ? "Sign In to AVENUE"
              : mode === "register"
              ? "Create Your Account"
              : mode === "forgot"
              ? "Reset Your Password"
              : "Continue with Google"}
          </h3>
          {!isPage && (
            <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
              <X size={14} />
            </button>
          )}
        </div>

        {(mode === "login" || mode === "register") && (
          <>
            <div className="nav-tabs" style={{ marginBottom: 14 }}>
              <button
                type="button"
                className={`nav-tab ${mode === "login" ? "active" : ""}`}
                onClick={() => switchMode("login")}
              >
                Sign In
              </button>
              <button
                type="button"
                className={`nav-tab ${mode === "register" ? "active" : ""}`}
                onClick={() => switchMode("register")}
              >
                Create Account
              </button>
            </div>

            {options.google && (
              <>
                <div className="oauth-stack">
                  <button
                    type="button"
                    className="oauth-btn"
                    disabled={submitting}
                    onClick={handleStartOAuth}
                  >
                    <GoogleIcon /> Continue with Google
                  </button>
                </div>

                <div className="auth-divider">or continue with username</div>
              </>
            )}

            <form
              key={mode}
              autoComplete={signingUp ? "off" : "on"}
              onSubmit={handleSubmit}
              style={{ display: "flex", flexDirection: "column", gap: 10 }}
            >
              <div className="field">
                <label htmlFor={signingUp ? "signup-username" : "username"}>Username</label>
                <input
                  required
                  id={signingUp ? "signup-username" : "username"}
                  name={signingUp ? "signup-username" : "username"}
                  autoComplete={signingUp ? "off" : "username"}
                  {...signupGuard}
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="Enter username"
                />
              </div>

              {mode === "register" && (
                <div className="field">
                  <label htmlFor="signup-full-name">Full Name</label>
                  <input
                    required
                    id="signup-full-name"
                    name="signup-full-name"
                    autoComplete="off"
                    {...signupGuard}
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    placeholder="Enter your full name"
                  />
                </div>
              )}

              <div className="field">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    marginBottom: 4,
                  }}
                >
                  <label htmlFor={signingUp ? "signup-password" : "password"} style={{ marginBottom: 0 }}>
                    Password
                  </label>
                  {mode === "login" && options.password_reset && (
                    <button
                      type="button"
                      className="link-btn"
                      onClick={() => {
                        setMode("forgot");
                        setCodeIssued(false);
                        resetMessages();
                      }}
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <input
                  required
                  type="password"
                  id={signingUp ? "signup-password" : "password"}
                  name={signingUp ? "signup-password" : "password"}
                  autoComplete={signingUp ? "new-password" : "current-password"}
                  {...signupGuard}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter password"
                />
              </div>

              {infoMsg && (
                <div className="toast-banner toast-success" style={{ marginTop: 0 }}>
                  <span>{infoMsg}</span>
                </div>
              )}
              {error && (
                <div className="toast-banner toast-error" style={{ marginTop: 0 }}>
                  <span>{error}</span>
                </div>
              )}

              <button type="submit" className="btn btn-primary" disabled={submitting}>
                {submitting ? "Signing in..." : mode === "login" ? "Sign In" : "Create Account"}
              </button>
            </form>
          </>
        )}

        {mode === "forgot" && (
          <div>
            <button
              type="button"
              className="link-btn"
              style={{ display: "inline-flex", alignItems: "center", gap: 4, marginBottom: 12 }}
              onClick={() => {
                setMode("login");
                resetMessages();
              }}
            >
              <ArrowLeft size={13} /> Back to Sign In
            </button>

            {!codeIssued ? (
              <form
                onSubmit={handleRequestResetCode}
                style={{ display: "flex", flexDirection: "column", gap: 10 }}
              >
                <div className="field">
                  <label>Username</label>
                  <input
                    required
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="Enter your username"
                  />
                </div>
                {error && (
                  <div className="toast-banner toast-error" style={{ marginTop: 0 }}>
                    <span>{error}</span>
                  </div>
                )}
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  <Mail size={14} /> {submitting ? "Sending..." : "Send Verification Code"}
                </button>
              </form>
            ) : (
              <form
                onSubmit={handleConfirmReset}
                style={{ display: "flex", flexDirection: "column", gap: 10 }}
              >
                {infoMsg && (
                  <div className="toast-banner toast-info" style={{ marginTop: 0 }}>
                    <span>{infoMsg}</span>
                  </div>
                )}
                <div className="field">
                  <label>6-Digit Verification Code</label>
                  <input
                    required
                    value={resetCode}
                    onChange={(e) => setResetCode(e.target.value)}
                    placeholder="Enter 6-digit code"
                  />
                </div>
                <div className="field">
                  <label>New Password (min 6 characters)</label>
                  <input
                    required
                    minLength={6}
                    type="password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="Enter new password"
                  />
                </div>
                {error && (
                  <div className="toast-banner toast-error" style={{ marginTop: 0 }}>
                    <span>{error}</span>
                  </div>
                )}
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? "Updating..." : "Update Password"}
                </button>
              </form>
            )}
          </div>
        )}

        {mode === "oauth_consent" && (
          <div>
            <button
              type="button"
              className="link-btn"
              style={{ display: "inline-flex", alignItems: "center", gap: 4, marginBottom: 12 }}
              onClick={() => {
                setMode("login");
                resetMessages();
              }}
            >
              <ArrowLeft size={13} /> Back to Sign In
            </button>

            <form
              onSubmit={handleCompleteOAuth}
              style={{ display: "flex", flexDirection: "column", gap: 10 }}
            >
              <div className="field">
                <label>Google Email</label>
                <input
                  required
                  type="email"
                  value={oauthEmail}
                  onChange={(e) => setOauthEmail(e.target.value)}
                  placeholder="you@example.com"
                />
              </div>
              <div className="field">
                <label>Display Name</label>
                <input
                  required
                  value={oauthName}
                  onChange={(e) => setOauthName(e.target.value)}
                  placeholder="Your Name"
                />
              </div>
              {error && (
                <div className="toast-banner toast-error" style={{ marginTop: 0 }}>
                  <span>{error}</span>
                </div>
              )}
              <button type="submit" className="btn btn-primary" disabled={submitting}>
                {submitting
                  ? "Connecting..."
                  : "Continue with Google"}
              </button>
            </form>
          </div>
        )}
    </AuthFrame>
  );
}

function AuthFrame({ isPage, children }: { isPage: boolean; children: React.ReactNode }) {
  if (isPage) return <div className="auth-panel">{children}</div>;
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Account Sign In">
      <div className="modal-card">{children}</div>
    </div>
  );
}
