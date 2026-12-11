import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "path";

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      input: {
        main: resolve(__dirname, "index.html"),
        admin: resolve(__dirname, "admin.html"),
        student: resolve(__dirname, "student.html"),
        student2: resolve(__dirname, "student2.html"),
        student3: resolve(__dirname, "student3.html"),
        student4: resolve(__dirname, "student4.html"),
        student5: resolve(__dirname, "student5.html"),
        student6: resolve(__dirname, "student6.html"),
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api/admin": {
        // The secured admin service is separate from the participant service.
        // Keep this rule before /api because both prefixes match.
        // 8002-8101 are reserved by Hyper-V on this Windows machine.
        target: "http://127.0.0.1:8102",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
      "/join": {
        // Class QR link (step 2): the student app redirects /join?s=... to /student6.html?s=...
        target: "http://127.0.0.1:8001",
        changeOrigin: true,
      },
      "/api": {
        // Student v6 uses the strict, deployment-equivalent student app.
        target: "http://127.0.0.1:8001",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
