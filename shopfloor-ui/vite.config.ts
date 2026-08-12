import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

/**
 * Standalone shop-floor client.
 *
 * Dev: this Vite server (5173) proxies everything Frappe-shaped to the bench on
 * 8007, so REST calls stay same-origin and the `sid` session cookie is sent
 * normally -- no CORS configuration needed on the Frappe side. Realtime traffic is
 * the exception and connects directly; see the note on the proxy table below.
 *
 * Prod: `yarn build` emits into the app's public folder, where Frappe serves it at
 * /assets/outpost_ops/shopfloor/ -- same origin as the API by construction.
 */
// Deliberately app-specific: a generic name like FRAPPE_URL is very likely to
// already be exported in a Frappe developer's shell for a different bench.
const FRAPPE_HTTP = process.env.SHOPFLOOR_API_URL ?? "http://localhost:8007";

export default defineConfig({
  plugins: [react()],
  base: "/assets/outpost_ops/shopfloor/",
  build: {
    outDir: "../outpost_ops/public/shopfloor",
    emptyOutDir: true,
    sourcemap: true,
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: FRAPPE_HTTP, changeOrigin: false },
      "/files": { target: FRAPPE_HTTP, changeOrigin: false },
      "/private": { target: FRAPPE_HTTP, changeOrigin: false },
      "/printview": { target: FRAPPE_HTTP, changeOrigin: false },
      // Realtime is NOT proxied: the client connects straight to the bench's
      // socket.io port using the URL the server hands it, because Frappe's socket
      // server needs the site name as its namespace and accepts the cross-origin
      // request itself. Proxying it here would only hide that from the developer.
    },
  },
});
