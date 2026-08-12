/**
 * Realtime connection to Frappe's socket.io server.
 *
 * The second half of the dual-backend split: Frappe/Python is the system of
 * record reached over REST, this socket is a push channel and nothing else.
 *
 * Design rules that make it safe:
 *
 * - **Events are hints, never data.** Every handler re-fetches through the REST
 *   API. A dropped packet therefore costs a repaint, not correctness -- and a
 *   tablet that was asleep, backgrounded or in a tunnel recovers by itself.
 * - **Rooms are asked for, never invented.** We can only join rooms the server
 *   polices (`doc_subscribe` re-checks document permission, `doctype_subscribe`
 *   re-checks read permission), so the socket cannot become a way around company
 *   isolation.
 * - Authentication is the same `sid` cookie the REST calls use; in dev the Vite
 *   proxy forwards it to port 9007, so this stays same-origin.
 */

import { io, type Socket } from "socket.io-client";

import type { ProductionEvent, SessionContext } from "./types";

export type ConnectionState = "connecting" | "connected" | "disconnected";

interface Handlers {
  onDetail: (event: ProductionEvent) => void;
  onListChanged: () => void;
  onState: (state: ConnectionState) => void;
}

export class RealtimeClient {
  private socket: Socket | null = null;
  private subscribedDocs = new Set<string>();
  private readonly config: SessionContext["realtime"];
  private readonly handlers: Handlers;

  constructor(config: SessionContext["realtime"], handlers: Handlers) {
    this.config = config;
    this.handlers = handlers;
  }

  connect() {
    if (this.socket) return;

    this.handlers.onState("connecting");

    // The server tells us where to connect and which namespace to use -- Frappe
    // runs one socket.io process for every site on the bench and separates them
    // by namespace (the site name), so the default "/" namespace fails auth.
    // In dev this is cross-origin (8007 -> 9007), which the socket server allows:
    // its CORS is origin/credentials-open and its auth middleware compares only
    // the hostname. The `sid` cookie rides along thanks to withCredentials.
    this.socket = io(`${this.config.url}${this.config.namespace}`, {
      withCredentials: true,
      transports: ["websocket", "polling"],
      reconnectionDelay: 500,
      reconnectionDelayMax: 5_000,
    });

    this.socket.on("connect", () => {
      this.handlers.onState("connected");
      // Re-subscribe after every reconnect: the server does not remember us, and
      // a silent failure to re-join would look exactly like "no production today".
      this.socket?.emit(this.config.subscribe_doctype, this.config.doctype);
      for (const docname of this.subscribedDocs) {
        this.socket?.emit(this.config.subscribe_doc, this.config.doctype, docname);
      }
      // Anything could have changed while we were away.
      this.handlers.onListChanged();
    });

    this.socket.on("disconnect", () => this.handlers.onState("disconnected"));
    this.socket.on("connect_error", () => this.handlers.onState("disconnected"));

    this.socket.on(this.config.detail_event, (payload: ProductionEvent) => {
      this.handlers.onDetail(payload);
    });

    this.socket.on(this.config.list_event, () => {
      this.handlers.onListChanged();
    });
  }

  /** Watch one Work Order. The server re-checks permission before joining. */
  watchDoc(docname: string) {
    if (this.subscribedDocs.has(docname)) return;
    this.subscribedDocs.add(docname);
    this.socket?.emit(this.config.subscribe_doc, this.config.doctype, docname);
  }

  unwatchDoc(docname: string) {
    if (!this.subscribedDocs.delete(docname)) return;
    this.socket?.emit("doc_unsubscribe", this.config.doctype, docname);
  }

  disconnect() {
    this.socket?.disconnect();
    this.socket = null;
    this.subscribedDocs.clear();
    this.handlers.onState("disconnected");
  }
}
