# Foundry AI 2.0 — frontend

React 19 + TypeScript + Vite, Tailwind CSS v4, TanStack Query, React Flow, React Three Fiber, Recharts.

```bash
npm install
npm run dev     # http://localhost:5173, proxies /api to http://127.0.0.1:8000
npm run build   # type-check + production bundle in dist/ (served by the backend)
```

`src/lib/types.ts` mirrors the backend Pydantic schemas; `src/lib/api.ts` is the typed API client.
Optional env: `VITE_API_BASE` (separate API origin), `VITE_API_KEY`. See the repository README.
