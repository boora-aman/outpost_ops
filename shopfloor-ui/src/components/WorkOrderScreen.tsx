import { useCallback, useEffect, useRef, useState } from "react";

import * as api from "../lib/api";
import type { BatchLabel, ProductionEvent, SessionContext, WorkOrderDetail } from "../lib/types";
import { BatchPanel } from "./BatchPanel";
import { LabelDialog } from "./LabelDialog";
import { MaterialPanel } from "./MaterialPanel";
import { ProductionForm } from "./ProductionForm";

interface Props {
  name: string;
  session: SessionContext;
  /** Increments whenever a realtime event for this Work Order arrives. */
  liveTick: number;
  lastEvent: ProductionEvent | null;
  onBack: () => void;
  onChanged: () => void;
}

export function WorkOrderScreen({ name, session, liveTick, lastEvent, onBack, onChanged }: Props) {
  const [detail, setDetail] = useState<WorkOrderDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [flash, setFlash] = useState(false);
  const [label, setLabel] = useState<BatchLabel | null>(null);
  const flashTimer = useRef<number | null>(null);

  const load = useCallback(
    async (silent = false) => {
      if (!silent) setError(null);
      try {
        setDetail(await api.getWorkOrder(name));
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : "Could not load the work order.");
      }
    },
    [name],
  );

  useEffect(() => {
    void load();
  }, [load]);

  // A realtime event is only a hint: re-fetch through the API so permissions and
  // company isolation are re-applied, and so a missed packet cannot leave the
  // screen showing numbers that never existed.
  useEffect(() => {
    if (liveTick === 0) return;
    void load(true);

    setFlash(true);
    if (flashTimer.current) window.clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => setFlash(false), 1200);
  }, [liveTick, load]);

  useEffect(() => () => {
    if (flashTimer.current) window.clearTimeout(flashTimer.current);
  }, []);

  async function run(action: () => Promise<unknown>, success: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(success);
      await load(true);
      onChanged();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The action was refused.");
    } finally {
      setBusy(false);
    }
  }

  if (error && !detail) {
    return (
      <div className="card">
        <p className="alert alert-error">{error}</p>
        <button className="btn btn-ghost" onClick={onBack}>
          Back to work orders
        </button>
      </div>
    );
  }

  if (!detail) return <div className="card muted">Loading…</div>;

  const workOrder = detail.work_order;
  const otherOperator = lastEvent && lastEvent.by !== session.user ? lastEvent.by : null;

  return (
    <section className="wo-screen">
      <div className="wo-header">
        <button className="btn btn-ghost btn-sm" onClick={onBack}>
          ← Work orders
        </button>
        <div className="wo-header-main">
          <h1>{workOrder.name}</h1>
          <p className="muted">
            {workOrder.production_item}
            {workOrder.item_name ? ` · ${workOrder.item_name}` : ""} · {workOrder.company}
          </p>
        </div>
        <span className={`pill pill-${workOrder.status.toLowerCase().replace(/\s+/g, "-")}`}>
          {workOrder.status}
        </span>
      </div>

      <div className={`metrics-strip card ${flash ? "flash" : ""}`}>
        <div>
          <span className="metric-value">{workOrder.qty}</span>
          <span className="metric-label">Planned</span>
        </div>
        <div>
          <span className="metric-value">{workOrder.produced_qty}</span>
          <span className="metric-label">Produced</span>
        </div>
        <div>
          <span className="metric-value">{workOrder.process_loss_qty}</span>
          <span className="metric-label">Rejected</span>
        </div>
        <div>
          <span className="metric-value">{workOrder.pending_qty}</span>
          <span className="metric-label">Pending</span>
        </div>
        <div>
          <span className="metric-value">{workOrder.assigned_qty}</span>
          <span className="metric-label">In batches</span>
        </div>
      </div>

      {otherOperator ? (
        <p className="alert alert-info">
          Updated by {otherOperator} at {new Date(lastEvent!.at).toLocaleTimeString()}.
        </p>
      ) : null}
      {notice ? <p className="alert alert-ok">{notice}</p> : null}
      {error ? <p className="alert alert-error">{error}</p> : null}

      <div className="wo-actions">
        <button
          className="btn btn-secondary"
          disabled={busy || Boolean(workOrder.actual_start_date)}
          onClick={() => void run(() => api.startProduction(workOrder.name), "Production started.")}
        >
          {workOrder.actual_start_date ? "Started" : "Start production"}
        </button>
        <button
          className="btn btn-ghost"
          disabled={busy || workOrder.pending_qty > 0}
          onClick={() =>
            void run(() => api.completeProduction(workOrder.name), "Work order completed.")
          }
        >
          Complete
        </button>
      </div>

      <div className="wo-columns">
        <div className="wo-column">
          <MaterialPanel rows={detail.materials} flash={flash} />

          <BatchPanel
            workOrder={workOrder}
            batches={detail.batches}
            canAssign={session.can_assign_batch}
            busy={busy}
            onAssign={(qty) =>
              void run(
                () => api.assignBatch({ work_order: workOrder.name, qty }),
                "Batch reserved. It can be printed now.",
              )
            }
            onShowLabel={(assignment) => {
              void (async () => {
                try {
                  setLabel(await api.getBatchLabel(assignment));
                } catch (caught) {
                  setError(caught instanceof Error ? caught.message : "Could not load the label.");
                }
              })();
            }}
          />
        </div>

        <div className="wo-column">
          {detail.can_record && session.can_record_production ? (
            <ProductionForm
              detail={detail}
              busy={busy}
              onSubmit={(payload) =>
                void run(
                  () => api.recordProduction({ work_order: workOrder.name, ...payload }),
                  "Production recorded.",
                )
              }
            />
          ) : (
            <div className="card muted">
              {detail.can_record
                ? "You do not have permission to record production."
                : "Nothing left to produce on this work order."}
            </div>
          )}

          <div className="card">
            <div className="card-head">
              <h2>Production log</h2>
            </div>
            {detail.production_log.length === 0 ? (
              <p className="muted small">Nothing recorded yet.</p>
            ) : (
              <ul className="log-list">
                {detail.production_log.map((row) => (
                  <li key={row.name} className={row.stock_entry_cancelled ? "cancelled" : ""}>
                    <div>
                      <span className="strong">{row.accepted_qty}</span> accepted
                      {row.rejected_qty ? (
                        <>
                          {" · "}
                          <span className="text-warn">{row.rejected_qty} rejected</span>
                          {row.rejection_reason ? ` (${row.rejection_reason})` : ""}
                        </>
                      ) : null}
                      {row.stock_entry_cancelled ? <span className="pill pill-warn">cancelled</span> : null}
                    </div>
                    <div className="muted small">
                      <span className="mono">{row.batch}</span> · {row.operator} ·{" "}
                      {new Date(row.posting_datetime).toLocaleString()}
                    </div>
                    {row.remarks ? <div className="muted small">“{row.remarks}”</div> : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>

      {label ? (
        <LabelDialog
          label={label}
          onClose={() => setLabel(null)}
          onPrint={() => {
            void (async () => {
              const url = await api.getPrintUrl(label.assignment);
              window.open(url, "_blank", "noopener");
            })();
          }}
        />
      ) : null}
    </section>
  );
}
