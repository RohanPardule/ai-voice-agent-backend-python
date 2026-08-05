# Voice Agent Backend

FastAPI backend for the Innowrap OpenAI Realtime voice sales agent.

## Railway deploy

1. Push this repo to GitHub
2. [Railway](https://railway.app) → **New Project** → **Deploy from GitHub**
3. Select `ai-voice-agent-backend-python`
4. Add **Variables** (Settings → Variables):

| Variable | Example |
|----------|---------|
| `OPENAI_API_KEY` | `sk-...` |
| `OPENAI_REALTIME_MODEL` | `gpt-realtime` |
| `OPENAI_REALTIME_VOICE` | `marin` |
| `CORS_ORIGINS` | `https://ai-voice-agent-three-xi.vercel.app` |
| `CORS_ORIGIN_REGEX` | `https://.*\.vercel\.app` |
| `CLIENT_SECRET_TTL_SECONDS` | `600` |

5. Railway builds from `Dockerfile` (see `railway.json`)
6. Copy the public URL (e.g. `https://xxx.up.railway.app`) into your Vercel frontend env:

```env
VITE_BACKEND_URL=https://xxx.up.railway.app
```

## Local Docker

```bash
docker build -t voice-agent-backend .
docker run -p 8000:8000 --env-file .env voice-agent-backend
```

Health: http://localhost:8000/health

## API docs

- Swagger: `/docs`
- Frontend integration: `FRONTEND_INTEGRATION.md`
