# RAAI Agent | Interactive portfolio showcase

Full React workspace with a browser-only demonstration adapter, sample sources, citations, chat drafts, review and publication, library search, numeric evidence calculations, and model settings. The sample records and calculations use fictional demonstration data. The browser simulates local model and background jobs; the real project runs Ollama and FastAPI locally.

## Run the showcase

```bash
npm ci
npm run dev -- --port 9313
```

Open http://127.0.0.1:9313/ and use **زياد · Enter demo** or launch code `12345`.

## Vercel

Import the `frontend-deploy` branch, Framework Vite, root directory `.`, build command `npm run build`, output directory `dist`. No environment variables required. Demo changes remain in session storage; document uploads demonstrate staging metadata without parsing private documents.
