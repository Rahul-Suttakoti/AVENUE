import { useCallback, useEffect, useState } from "react";
import { ArrowDownToLine, ArrowUpFromLine, Link2, RefreshCw, Webhook } from "lucide-react";
import { api } from "../api";
import type { ListingSyncRun, ListingsStatus } from "../types";

interface PartnerListingsPanelProps {
  onSynced: () => Promise<void>;
}

function timeAgo(iso: string | null | undefined): string {
  if (!iso) return "Never";
  const secs = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  if (secs < 60) return `${secs}s ago`;
  if (secs < 3600) return `${Math.round(secs / 60)} min ago`;
  if (secs < 86400) return `${Math.round(secs / 3600)} h ago`;
  return new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

function runSummary(run: ListingSyncRun): string {
  if (run.status === "FAILED") return run.error ?? "Failed";
  if (run.direction === "PUSH") return run.pushed ? `${run.pushed} sent` : "Nothing new to send";
  const parts = [
    run.created && `${run.created} added`,
    run.updated && `${run.updated} updated`,
    run.removed && `${run.removed} removed`,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "No changes";
}

function StatusPill({ run }: { run: ListingSyncRun | null | undefined }) {
  if (!run) return <span className="pill">Not run yet</span>;
  if (run.status === "SUCCESS") return <span className="pill pill-emerald">OK</span>;
  if (run.status === "FAILED") return <span className="pill pill-rose">Failed</span>;
  return <span className="pill pill-amber">Running</span>;
}

const DIRECTION_LABEL: Record<ListingSyncRun["direction"], string> = {
  PULL: "Import",
  PUSH: "Publish",
  WEBHOOK: "Live update",
};

export function PartnerListingsPanel({ onSynced }: PartnerListingsPanelProps) {
  const [status, setStatus] = useState<ListingsStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setStatus(await api.getListingsStatus());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load partner sync status.");
    }
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 30_000);
    return () => window.clearInterval(timer);
  }, [load]);

  const syncNow = async () => {
    setBusy(true);
    try {
      await api.syncListingsNow();
      await load();
      await onSynced();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sync failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card">
      <div className="card-header">
        <div>
          <h3 className="card-title">
            <Link2 size={16} color="var(--blue)" />
            Partner Listings Sync
          </h3>
          <p style={{ margin: "3px 0 0", fontSize: 12, color: "var(--ink-muted)" }}>
            {status?.enabled && status.provider
              ? `Connected to ${status.provider.name}. Imports run every ${Math.round(
                  (status.sync_interval_seconds ?? 300) / 60
                )} min; partners can also send live updates.`
              : "No listings partner connected. Set LISTINGS_PROVIDER in the backend .env to turn it on."}
          </p>
        </div>
        {status?.enabled && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={syncNow} disabled={busy}>
            <RefreshCw size={12} className={busy ? "spin" : undefined} /> {busy ? "Syncing…" : "Sync now"}
          </button>
        )}
      </div>

      {error && (
        <div className="toast-banner toast-error" style={{ marginTop: 0 }}>
          <span>{error}</span>
        </div>
      )}

      {status?.enabled && (
        <>
          <div className="partner-sync-grid">
            <div className="partner-sync-tile">
              <div className="partner-sync-label">
                <ArrowDownToLine size={13} /> Import from partner <StatusPill run={status.last_pull} />
              </div>
              <div className="partner-sync-value">{status.active_shows ?? 0} live showtimes</div>
              <div className="partner-sync-meta">
                {status.removed_shows ? `${status.removed_shows} withdrawn · ` : ""}
                Last run {timeAgo(status.last_pull?.finished_at)}
              </div>
            </div>
            <div className="partner-sync-tile">
              <div className="partner-sync-label">
                <ArrowUpFromLine size={13} /> Publish to partner <StatusPill run={status.last_push} />
              </div>
              <div className="partner-sync-value">{status.pushed_shows ?? 0} AVENUE events shared</div>
              <div className="partner-sync-meta">
                {status.push_enabled ? `Last run ${timeAgo(status.last_push?.finished_at)}` : "Publishing is off"}
              </div>
            </div>
            <div className="partner-sync-tile">
              <div className="partner-sync-label">
                <Webhook size={13} /> Live updates <StatusPill run={status.last_webhook} />
              </div>
              <div className="partner-sync-value" style={{ fontSize: 13, fontFamily: "monospace" }}>
                POST {status.webhook_url}
              </div>
              <div className="partner-sync-meta">Last received {timeAgo(status.last_webhook?.finished_at)}</div>
            </div>
          </div>

          {status.recent_runs.length > 0 && (
            <div className="data-table-wrap" style={{ marginTop: 12 }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Type</th>
                    <th>Triggered by</th>
                    <th>Status</th>
                    <th>Result</th>
                  </tr>
                </thead>
                <tbody>
                  {status.recent_runs.map((run) => (
                    <tr key={run.id}>
                      <td>{timeAgo(run.started_at)}</td>
                      <td>{DIRECTION_LABEL[run.direction]}</td>
                      <td style={{ textTransform: "capitalize" }}>{run.trigger}</td>
                      <td>
                        <StatusPill run={run} />
                      </td>
                      <td style={{ color: run.status === "FAILED" ? "var(--brand)" : "var(--ink-secondary)" }}>
                        {runSummary(run)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
