# SlotLock — Frontend

React 19 + TypeScript + Vite + Tailwind CSS v4 + TanStack Query.

## Run locally

```bash
cd frontend
npm install
npm run dev          # http://localhost:3000
```

The dev server proxies nothing by default; it calls the backend directly at
`VITE_API_URL` (default `http://localhost:8000`).

## Build / lint / format

```bash
npm run build        # tsc --noEmit && vite build
npm run lint
npm run format
```

## Run via Docker (from repo root)

```bash
docker compose up --build frontend
```
