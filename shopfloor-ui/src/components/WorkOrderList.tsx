import type { WorkOrderRow } from "../lib/types";

interface Props {
  rows: WorkOrderRow[];
  loading: boolean;
  search: string;
  onSearch: (value: string) => void;
  onOpen: (name: string) => void;
}

function pct(produced: number, qty: number): number {
  if (!qty) return 0;
  return Math.min(100, Math.round((produced / qty) * 100));
}

export function WorkOrderList({ rows, loading, search, onSearch, onOpen }: Props) {
  return (
    <section>
      <div className="toolbar">
        <input
          className="search"
          type="search"
          placeholder="Search work order or item…"
          value={search}
          onChange={(e) => onSearch(e.target.value)}
        />
        {loading ? <span className="muted small">Refreshing…</span> : null}
      </div>

      {!loading && rows.length === 0 ? (
        <div className="card empty">
          <p>No open work orders.</p>
          <p className="muted small">
            A work order must be submitted in ERPNext before it appears here.
          </p>
        </div>
      ) : null}

      <div className="wo-grid">
        {rows.map((row) => (
          <button key={row.name} className="card wo-card" onClick={() => onOpen(row.name)}>
            <div className="wo-card-head">
              <div>
                <div className="wo-name">{row.name}</div>
                <div className="wo-item">
                  {row.production_item}
                  {row.item_name ? ` · ${row.item_name}` : ""}
                </div>
              </div>
              <span className={`pill pill-${row.status.toLowerCase().replace(/\s+/g, "-")}`}>
                {row.status}
              </span>
            </div>

            <div className="progress">
              <div className="progress-bar" style={{ width: `${pct(row.produced_qty, row.qty)}%` }} />
            </div>

            <div className="wo-metrics">
              <div>
                <span className="metric-value">{row.qty}</span>
                <span className="metric-label">Planned</span>
              </div>
              <div>
                <span className="metric-value">{row.produced_qty}</span>
                <span className="metric-label">Produced</span>
              </div>
              <div>
                <span className="metric-value">{row.pending_qty}</span>
                <span className="metric-label">Pending</span>
              </div>
              <div>
                <span className="metric-value">{row.assigned_qty}</span>
                <span className="metric-label">In batches</span>
              </div>
            </div>

            <div className="wo-card-foot">
              <span className={`dot ${row.material_ok ? "dot-ok" : "dot-warn"}`} />
              <span className="muted small">
                {row.material_ok ? "Material available" : "Material short"}
              </span>
              <span className="muted small spacer">{row.company}</span>
            </div>
          </button>
        ))}
      </div>
    </section>
  );
}
