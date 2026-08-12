import { useState } from "react";

import type { BatchRow, WorkOrderDetail } from "../lib/types";

interface Props {
  detail: WorkOrderDetail;
  busy: boolean;
  onSubmit: (payload: {
    qty: number;
    rejected_qty: number;
    rejection_reason: string | null;
    remarks: string | null;
    batch: string | null;
  }) => void;
}

export function ProductionForm({ detail, busy, onSubmit }: Props) {
  const openBatches: BatchRow[] = detail.batches.filter((batch) => batch.pending_qty > 0);

  const [qty, setQty] = useState("");
  const [rejected, setRejected] = useState("");
  const [reason, setReason] = useState("");
  const [remarks, setRemarks] = useState("");
  const [batch, setBatch] = useState("");

  const rejectedQty = Number(rejected) || 0;
  const attempted = Number(qty) || 0;
  const accepted = Math.max(attempted - rejectedQty, 0);

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (attempted <= 0) return;
    onSubmit({
      qty: attempted,
      rejected_qty: rejectedQty,
      rejection_reason: rejectedQty ? reason || null : null,
      remarks: remarks.trim() || null,
      batch: batch || null,
    });
  }

  return (
    <form className="card" onSubmit={submit}>
      <div className="card-head">
        <h2>Record production</h2>
        <span className="muted small">{detail.work_order.pending_qty} pending</span>
      </div>

      <div className="form-grid">
        <label className="field">
          <span>Quantity produced</span>
          <input
            type="number"
            min="0.01"
            step="any"
            max={detail.work_order.pending_qty}
            value={qty}
            onChange={(e) => setQty(e.target.value)}
            required
          />
        </label>

        <label className="field">
          <span>Rejected</span>
          <input
            type="number"
            min="0"
            step="any"
            value={rejected}
            onChange={(e) => setRejected(e.target.value)}
          />
        </label>

        <label className="field">
          <span>Rejection reason</span>
          <select
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            disabled={!rejectedQty}
            required={Boolean(rejectedQty)}
          >
            <option value="">{rejectedQty ? "Select a reason…" : "—"}</option>
            {detail.rejection_reasons.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span>Batch</span>
          <select value={batch} onChange={(e) => setBatch(e.target.value)}>
            <option value="">Oldest open batch</option>
            {openBatches.map((option) => (
              <option key={option.batch} value={option.batch}>
                {option.batch} ({option.pending_qty} left)
              </option>
            ))}
          </select>
        </label>
      </div>

      <label className="field">
        <span>Remarks</span>
        <textarea rows={2} value={remarks} onChange={(e) => setRemarks(e.target.value)} />
      </label>

      {attempted > 0 ? (
        <p className="muted small">
          {accepted} unit{accepted === 1 ? "" : "s"} into finished goods
          {rejectedQty ? `, ${rejectedQty} booked as process loss` : ""}. Raw material is consumed
          for all {attempted}.
        </p>
      ) : null}

      <button className="btn btn-primary btn-block" type="submit" disabled={busy || !detail.can_record}>
        {busy ? "Recording…" : "Record production"}
      </button>
    </form>
  );
}
