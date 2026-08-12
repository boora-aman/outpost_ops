import type { MaterialRow } from "../lib/types";

interface Props {
  rows: MaterialRow[];
  /** Set briefly when a realtime event has just refreshed this panel. */
  flash: boolean;
}

export function MaterialPanel({ rows, flash }: Props) {
  const short = rows.filter((row) => !row.is_available);

  return (
    <div className={`card ${flash ? "flash" : ""}`}>
      <div className="card-head">
        <h2>Raw material</h2>
        {short.length ? (
          <span className="pill pill-warn">{short.length} short</span>
        ) : (
          <span className="pill pill-ok">All available</span>
        )}
      </div>

      <div className="table-scroll">
        <table className="table">
          <thead>
            <tr>
              <th>Item</th>
              <th className="num">Required</th>
              <th className="num">Available</th>
              <th className="num">Short by</th>
              <th>Warehouse</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.item_code} className={row.is_available ? "" : "row-warn"}>
                <td>
                  <div className="strong">{row.item_code}</div>
                  <div className="muted small">{row.item_name}</div>
                </td>
                <td className="num">
                  {row.pending_qty} {row.uom}
                </td>
                <td className="num">
                  {row.available_qty} {row.uom}
                </td>
                <td className="num">
                  {row.shortage_qty ? (
                    <span className="text-warn">
                      {row.shortage_qty} {row.uom}
                    </span>
                  ) : (
                    "—"
                  )}
                </td>
                <td className="muted small">{row.warehouse}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
