import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// /api 요청은 FastAPI(localhost:8000)로 프록시해 CORS 문제를 피한다.
// host: true → 같은 와이파이의 휴대폰에서 http://<맥 IP>:5173 으로 접속할 수 있다.
//   (API에 인증이 없으므로 신뢰할 수 있는 네트워크에서만 켜 둘 것)
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
