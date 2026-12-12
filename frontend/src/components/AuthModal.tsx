import { useState } from "react";
import { ArrowLeft, KeyRound, Mail, X } from "lucide-react";
import { api } from "../api";
import type { TokenResponse } from "../types";

interface AuthModalProps {
  open: boolean;
  onClose: () => void;
  onLogin: (username: string, password: string) => Promise<void>;
  onRegister: (username: string, displayName: string, password: string) => Promise<void>;
  onOAuthComplete: (res: TokenResponse) => void;
}

type ModalMode = "login" | "register" | "forgot" | "oauth_consent";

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

function GitHubIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">
      <path
        fill="#0F172A"
        d="M12 2C6.48 2 2 6.58 2 12.23c0 4.52 2.87 8.35 6.84 9.7.5.1.68-.22.68-.48 0-.24-.01-.87-.01-1.71-2.78.62-3.37-1.37-3.37-1.37-.45-1.18-1.11-1.5-1.11-1.5-.91-.64.07-.63.07-.63 1 .07 1.53 1.05 1.53 1.05.89 1.57 2.34 1.12 2.91.85.09-.66.35-1.12.63-1.38-2.22-.26-4.56-1.14-4.56-5.07 0-1.12.39-2.03 1.03-2.75-.1-.26-.45-1.3.1-2.71 0 0 .84-.27 2.75 1.05A9.3 9.3 0 0 1 12 6.84c.85 0 1.7.12 2.5.35 1.91-1.32 2.75-1.05 2.75-1.05.55 1.41.2 2.45.1 2.71.64.72 1.03 1.63 1.03 2.75 0 3.94-2.34 4.81-4.57 5.06.36.32.68.94.68 1.9 0 1.37-.01 2.47-.01 2.81 0 .27.18.59.69.48A10.22 10.22 0 0 0 22 12.23C22 6.58 17.52 2 12 2z"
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
}: AuthModalProps) {
  const [mode, setMode] = useState<ModalMode>("login");
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Password reset state
  const [resetCode, setResetCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [codeIssued, setCodeIssued] = useState(false);

  // OAuth state
  const [oauthProvider, setOauthProvider] = useState<"google" | "github">("google");
  const [oauthState, setOauthState] = useState("");
  const [oauthEmail, setOauthEmail] = useState("");
  const [oauthName, setOauthName] = useState("");

  if (!open) return null;

  const resetMessages = () => {
    setError(null);
    setInfoMsg(null);
  };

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

  const handleStartOAuth = async (provider: "google" | "github") => {
    resetMessages();
    setSubmitting(true);
    try {
      const start = await api.oauthStart(provider);
      if (start.mode === "external" && start.authorize_url) {
        window.location.href = start.authorize_url;
        return;
      }
      setOauthProvider(provider);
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
      const res = await api.oauthCallback(oauthProvider, {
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
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Account Sign In">
      <div className="modal-card">
        <div className="card-header" style={{ marginBottom: 12 }}>
          <h3 className="card-title">
            <KeyRound size={16} color="var(--brand)" />
            {mode === "login"
              ? "Sign In to AVENUE"
              : mode === "register"
              ? "Create Your Account"
              : mode === "forgot"
              ? "Reset Your Password"
              : `Continue with ${oauthProvider === "google" ? "Google" : "GitHub"}`}
          </h3>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
            <X size={14} />
          </button>
        </div>

        {(mode === "login" || mode === "register") && (
          <>
            <div className="nav-tabs" style={{ marginBottom: 14 }}>
              <button
                type="button"
                className={`nav-tab ${mode === "login" ? "active" : ""}`}
                onClick={() => {
                  setMode("login");
                  resetMessages();
                }}
              >
                Sign In
              </button>
              <button
                type="button"
                className={`nav-tab ${mode === "register" ? "active" : ""}`}
                onClick={() => {
                  setMode("register");
                  resetMessages();
                }}
              >
                Create Account
              </button>
            </div>

            <div className="oauth-stack">
              <button
                type="button"
                className="oauth-btn"
                disabled={submitting}
                onClick={() => handleStartOAuth("google")}
              >
                <GoogleIcon /> Google
              </button>
              <button
                type="button"
                className="oauth-btn"
                disabled={submitting}
                onClick={() => handleStartOAuth("github")}
              >
                <GitHubIcon /> GitHub
              </button>
            </div>

            <div className="auth-divider">or continue with username</div>

            <form
              onSubmit={handleSubmit}
              style={{ display: "flex", flexDirection: "column", gap: 10 }}
            >
              <div className="field">
                <label>Username</label>
                <input
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="Enter username"
                />
              </div>

              {mode === "register" && (
                <div className="field">
                  <label>Full Name</label>
                  <input
                    required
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
                  <label style={{ marginBottom: 0 }}>Password</label>
                  {mode === "login" && (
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
                <label>
                  {oauthProvider === "google" ? "Google Email" : "GitHub Email"}
                </label>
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
                  : `Continue with ${oauthProvider === "google" ? "Google" : "GitHub"}`}
              </button>
            </form>
          </div>
        )}
      </div>
    </div>
  );
}
