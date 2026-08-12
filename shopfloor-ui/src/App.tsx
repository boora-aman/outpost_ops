import { useCallback, useEffect, useRef, useState } from "react";

import { Login } from "./components/Login";
import { WorkOrderList } from "./components/WorkOrderList";
import { WorkOrderScreen } from "./components/WorkOrderScreen";
import * as api from "./lib/api";
import { RealtimeClient, type ConnectionState } from "./lib/realtime";
import type { ProductionEvent, SessionContext, WorkOrderRow } from "./lib/types";

export function App() {
  const [session, setSession] = useState<SessionContext | null>(null);
  const [booting, setBooting] = useState(true);
  const [company, setCompany] = useState<string>("");
  const [rows, setRows] = useState<WorkOrderRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [connection, setConnection] = useState<ConnectionState>("disconnected");
  const [liveTick, setLiveTick] = useState(0);
  const [lastEvent, setLastEvent] = useState<ProductionEvent | null>(null);

  const realtime = useRef<RealtimeClient | null>(null);
  const selectedRef = useRef<string | null>(null);
  selectedRef.current = selected;

  // ---------------------------------------------------------------- session
  const boot = useCallback(async () => {
    try {
      const context = await api.getSession();
      if (context.user === "Guest") {
        setSession(null);
        return;
      }
      setSession(context);
      setCompany((current) => current || context.default_company || context.companies[0] || "");
    } catch {
      setSession(null);
    } finally {
      setBooting(false);
    }
  }, []);

  useEffect(() => {
    void boot();
  }, [boot]);

  // --------------------------------------------------------------- realtime
  useEffect(() => {
    if (!session) return;

    const client = new RealtimeClient(session.realtime, {
      onDetail: (event) => {
        // Only repaint for the Work Order actually on screen.
        if (event.work_order !== selectedRef.current) return;
        setLastEvent(event);
        setLiveTick((tick) => tick + 1);
      },
      onListChanged: () => {
        // Content-free nudge: refresh the list through the permission-filtered API.
        void refreshList(true);
      },
      onState: setConnection,
    });

    client.connect();
    realtime.current = client;

    return () => {
      client.disconnect();
      realtime.current = null;
    };
    // refreshList is stable enough for this purpose; re-running on every list
    // change would tear the socket down and rebuild it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session]);

  useEffect(() => {
    if (!selected) return;
    realtime.current?.watchDoc(selected);
    return () => realtime.current?.unwatchDoc(selected);
  }, [selected]);

  // ------------------------------------------------------------------- list
  const refreshList = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      try {
        const result = await api.getWorkOrders({ company: company || undefined, search, limit: 30 });
        setRows(result.work_orders);
        setError(null);
      } catch (caught) {
        if (caught instanceof api.ApiError && caught.isAuthError) {
          setSession(null);
          return;
        }
        setError(caught instanceof Error ? caught.message : "Could not load work orders.");
      } finally {
        setLoading(false);
      }
    },
    [company, search],
  );

  useEffect(() => {
    if (!session) return;
    const handle = window.setTimeout(() => void refreshList(), search ? 250 : 0);
    return () => window.clearTimeout(handle);
  }, [session, refreshList, search]);

  // ------------------------------------------------------------------ render
  if (booting) {
    return <div className="boot">Loading shop floor…</div>;
  }

  if (!session) {
    return <Login onSuccess={() => void boot()} />;
  }

  return (
    <div className="app">
      <header className="app-bar">
        <div className="brand">
          <span className="login-logo small">OP</span>
          <span>Shop Floor</span>
        </div>

        <div className="app-bar-right">
          {session.companies.length > 1 ? (
            <select
              className="company-select"
              value={company}
              onChange={(event) => setCompany(event.target.value)}
            >
              {session.companies.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          ) : (
            <span className="muted small">{company}</span>
          )}

          <span className={`conn conn-${connection}`} title={`Realtime ${connection}`}>
            <span className="dot" />
            {connection === "connected" ? "Live" : connection === "connecting" ? "…" : "Offline"}
          </span>

          <span className="muted small">{session.full_name}</span>
          <button
            className="btn btn-ghost btn-sm"
            onClick={() => {
              void (async () => {
                await api.logout();
                setSession(null);
                setSelected(null);
              })();
            }}
          >
            Sign out
          </button>
        </div>
      </header>

      <main className="app-main">
        {error ? <p className="alert alert-error">{error}</p> : null}

        {selected ? (
          <WorkOrderScreen
            name={selected}
            session={session}
            liveTick={liveTick}
            lastEvent={lastEvent}
            onBack={() => {
              setSelected(null);
              setLastEvent(null);
              void refreshList(true);
            }}
            onChanged={() => void refreshList(true)}
          />
        ) : (
          <WorkOrderList
            rows={rows}
            loading={loading}
            search={search}
            onSearch={setSearch}
            onOpen={(name) => {
              setLastEvent(null);
              setSelected(name);
            }}
          />
        )}
      </main>
    </div>
  );
}
