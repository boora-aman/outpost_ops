import { useState } from "react";

import type { BatchRow, WorkOrderRow } from "../lib/types";

interface Props {
  workOrder: WorkOrderRow;
  batches: BatchRow[];
  canAssign: boolean;
  busy: boolean;
  onAssign: (qty: number) => void;
  onShowLabel: (assignment: string) => void;
}

/** A long-running work order accumulates batches; the shop floor cares about the
 * ones still open, so those come first and the rest stay one tap away. */
const VISIBLE_BATCHES = 6;

export function BatchPanel({ workOrder, batches, canAssign, busy, onAssign, onShowLabel }: Props) {
  const [qty, setQty] = useState<string>("");
  const [showAll, setShowAll] = useState(false);

  const unassigned = workOrder.unassigned_qty;

  const ordered = [...batches].sort((a, b) => Number(b.pending_qty > 0) - Number(a.pending_qty > 0));
  const visible = showAll ? ordered : ordered.slice(0, VISIBLE_BATCHES);
  const hidden = ordered.length - visible.length;

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const parsed = Number(qty);
    if (!parsed || parsed <= 0) return;
    onAssign(parsed);
    setQty("");
  }

  return (
    <div className="card">
      <div className="card-head">
        <h2>Batches</h2>
        <span className="muted small">{unassigned} unassigned</span>
      </div>

      {batches.length === 0 ? (
        <p className="muted small">
          No batch reserved yet. A batch number must exist before production so it can be printed
          on the label.
        </p>
      ) : (
        <ul className="batch-list">
          {visible.map((batch) => (
            <li key={batch.name}>
              <div>
                <div className="strong mono">{batch.batch}</div>
                <div className="muted small">
                  {batch.produced_qty} of {batch.qty} produced · exp {batch.expiry_date ?? "—"}
                </div>
              </div>
              <div className="batch-actions">
                <span className={`pill pill-${batch.status.toLowerCase().replace(/\s+/g, "-")}`}>
                  {batch.status}
                </span>
                <button className="btn btn-ghost btn-sm" onClick={() => onShowLabel(batch.name)}>
                  Label
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {hidden > 0 ? (
        <button className="btn btn-ghost btn-sm" onClick={() => setShowAll(true)}>
          Show {hidden} more batch{hidden === 1 ? "" : "es"}
        </button>
      ) : null}

      {canAssign && unassigned > 0 ? (
        <form className="inline-form" onSubmit={submit}>
          <input
            type="number"
            min="0.01"
            step="any"
            max={unassigned}
            placeholder={`Qty (max ${unassigned})`}
            value={qty}
            onChange={(e) => setQty(e.target.value)}
            required
          />
          <button className="btn btn-secondary" type="submit" disabled={busy}>
            {busy ? "Reserving…" : "Reserve batch"}
          </button>
        </form>
      ) : null}

      {canAssign && unassigned <= 0 ? (
        <p className="muted small">Every unit of this work order is already covered by a batch.</p>
      ) : null}
    </div>
  );
}
