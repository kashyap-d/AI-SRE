import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the console runs on :5173 and forwards API calls to the FastAPI server on :8000.
// In production FastAPI serves the built files itself, so everything is same-origin.
const api = "http://127.0.0.1:8000";
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: Object.fromEntries(["/incidents", "/webhooks", "/lab", "/readyz", "/healthz"].map((p) => [p, api])),
  },
});
