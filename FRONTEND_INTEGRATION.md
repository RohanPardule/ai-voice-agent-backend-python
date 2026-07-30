# Innowrap Voice Sales Agent — Frontend Integration Guide

Use this document in Cursor to implement a voice UI (React, Flutter Web, or any WebRTC-capable client) against the local backend.

## Architecture

```
[Your App]  --HTTP-->  [FastAPI backend :8000]  --HTTPS-->  [OpenAI Realtime API]
     |                                                        ^
     +-------- WebRTC audio + data channel (oai-events) -------+
```

- **Do NOT** put `OPENAI_API_KEY` in the frontend.
- The backend mints short-lived ephemeral tokens (`ek_...`) or proxies SDP.
- Audio flows **directly** between the client and OpenAI over WebRTC (low latency).
- Text events (transcripts, session state) use the WebRTC **data channel** named `oai-events`.

## Start the backend (local)

```bash
cd voice_agent_backend
pip install -r requirements.txt
# .env must contain: OPENAI_API_KEY=sk-...
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Swagger UI: http://localhost:8000/docs

## Backend endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | Health check |
| GET | `/api/config` | Public model/voice/connection info |
| POST | `/api/session/token` | **Recommended** — get ephemeral token + `call_id` |
| POST | `/api/session/webrtc` | Alternative — send SDP, get SDP answer |
| WebSocket | `/api/calls/{call_id}/events` | Frontend listens for server hangup signal |
| POST | `/api/calls/{call_id}/hangup` | **Server tells frontend to hang up** |
| GET | `/api/calls/{call_id}/status` | Polling fallback (`hangup_requested`) |

### POST `/api/session/token` (recommended)

**Request body (all optional):**

```json
{
  "language": "en",
  "voice": "marin",
  "context": "The user selected AI Agents & Automation."
}
```

**Response:**

```json
{
  "call_id": "uuid-here",
  "token": "ek_...",
  "expires_at": 1234567890,
  "session": { "...": "effective OpenAI session config" },
  "events_url": "/api/calls/uuid-here/events"
}
```

**Save `call_id`** — you need it to listen for backend hangup commands.

Pass `context` after your UI collects language + service so the agent continues naturally.

---

## Recommended client flow (WebRTC + ephemeral token)

### Step 1 — Get token from your backend

```javascript
const BACKEND = "http://localhost:8000";

const tokenRes = await fetch(`${BACKEND}/api/session/token`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    language: "en",
    voice: "marin",
    context: "User chose Flutter mobile app development.",
  }),
});
const { token, call_id } = await tokenRes.json();

const configRes = await fetch(`${BACKEND}/api/config`);
const { realtime_calls_url: REALTIME_CALLS_URL } = await configRes.json();
```

### Step 2 — WebRTC setup

```javascript
const pc = new RTCPeerConnection();

// Play agent audio
const audioEl = document.createElement("audio");
audioEl.autoplay = true;
pc.ontrack = (e) => { audioEl.srcObject = e.streams[0]; };

// Microphone in
const mic = await navigator.mediaDevices.getUserMedia({ audio: true });
pc.addTrack(mic.getTracks()[0]);

// Events channel (transcripts, session events)
const dc = pc.createDataChannel("oai-events");
dc.onmessage = (e) => {
  const event = JSON.parse(e.data);
  console.log("Realtime event:", event);
  // Handle: session.created, response.audio_transcript.delta,
  // conversation.item.input_audio_transcription.completed, etc.
};

// SDP offer → OpenAI
const offer = await pc.createOffer();
await pc.setLocalDescription(offer);

const sdpRes = await fetch(REALTIME_CALLS_URL, {
  method: "POST",
  headers: {
    Authorization: `Bearer ${token}`,
    "Content-Type": "application/sdp",
  },
  body: offer.sdp,
});

await pc.setRemoteDescription({ type: "answer", sdp: await sdpRes.text() });
```

### Step 3 — Seed conversation after connect

Your UI should handle welcome, language pick, and first service question **before** or **right after** connect. Then push context via `context` in the token request, or send a text item on the data channel:

```javascript
dc.onopen = () => {
  dc.send(JSON.stringify({
    type: "conversation.item.create",
    item: {
      type: "message",
      role: "user",
      content: [{ type: "input_text", text: "I want help with AI workflow automation." }],
    },
  }));
  dc.send(JSON.stringify({ type: "response.create" }));
};
```

### Step 4 — Listen for backend hangup (recommended)

When the call goes live, open a WebSocket to the backend. If the server (or you) calls `POST /api/calls/{call_id}/hangup`, the frontend receives `{"type":"hangup"}` and must run `endCall()`.

```javascript
let eventsSocket = null;

function connectCallEvents(callId, backendUrl) {
  const wsBase = backendUrl.replace(/^http/, "ws");
  eventsSocket = new WebSocket(`${wsBase}/api/calls/${callId}/events`);

  eventsSocket.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "hangup") {
      endCall(msg.reason);
    }
  };

  eventsSocket.onclose = () => {
    eventsSocket = null;
  };
}

// After token + WebRTC connect:
connectCallEvents(call_id, BACKEND);
setCallStatus("live");
```

**Who triggers hangup?** Anything that can call your backend:

```bash
curl -X POST http://127.0.0.1:8002/api/calls/{call_id}/hangup \
  -H "Content-Type: application/json" \
  -d '{"reason":"Thank you. We will contact you soon."}'
```

**Polling fallback** (if WebSocket fails):

```javascript
const poll = setInterval(async () => {
  const res = await fetch(`${BACKEND}/api/calls/${call_id}/status`);
  const data = await res.json();
  if (data.status === "hangup_requested") {
    clearInterval(poll);
    endCall(data.reason);
  }
}, 2000);
```

### Step 5 — End call (`endCall`)

One shared function used by: End button, keyboard, and backend hangup signal.

```javascript
let pc = null;
let micStream = null;
let audioEl = null;
let eventsSocket = null;
let removeKeyListener = null;

function endCall(reason) {
  if (!pc && !micStream && !eventsSocket) return;

  eventsSocket?.close();
  eventsSocket = null;

  if (removeKeyListener) {
    removeKeyListener();
    removeKeyListener = null;
  }

  micStream?.getTracks().forEach((t) => t.stop());
  micStream = null;

  if (audioEl) {
    audioEl.srcObject = null;
    audioEl = null;
  }

  pc?.close();
  pc = null;

  setCallStatus("ended");
  if (reason) setHangupMessage(reason);
}
```

### Optional — hang up on any key (client-side)

```javascript
function startKeyHangupListener() {
  const onKeyDown = (e) => {
    const tag = e.target?.tagName?.toLowerCase();
    if (tag === "input" || tag === "textarea" || e.target?.isContentEditable) return;
    e.preventDefault();
    endCall();
  };
  window.addEventListener("keydown", onKeyDown);
  removeKeyListener = () => window.removeEventListener("keydown", onKeyDown);
}
```

### React — backend hangup listener

```typescript
useEffect(() => {
  if (status !== "live" || !callId) return;

  const ws = new WebSocket(`${wsBackendUrl}/api/calls/${callId}/events`);
  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    if (msg.type === "hangup") endCall(msg.reason);
  };
  return () => ws.close();
}, [status, callId, endCall]);
```

---

## Alternative: unified WebRTC (backend proxies SDP)

Use when you prefer the backend to hold the API key for the entire handshake.

```javascript
const offer = await pc.createOffer();
await pc.setLocalDescription(offer);

const params = new URLSearchParams({
  language: "en",
  voice: "marin",
  context: "User selected enterprise web apps.",
});

const sdpRes = await fetch(
  `http://localhost:8000/api/session/webrtc?${params}`,
  {
    method: "POST",
    headers: { "Content-Type": "application/sdp" },
    body: offer.sdp,
  }
);

await pc.setRemoteDescription({ type: "answer", sdp: await sdpRes.text() });
```

---

## UI responsibilities (client-side)

1. **Pre-call screen**: welcome, language selector, service selector (or careers path).
2. **Call screen**: mic button, mute, end call, optional live transcript from data channel events.
3. **Backend hangup**: save `call_id` from token response → open WebSocket `/api/calls/{call_id}/events` → on `{type:"hangup"}` call `endCall()`.
4. **Pass `context`** to `/api/session/token` with the user's language + service choice.
4. **Do not** re-greet on every turn — the system prompt already handles that.
5. **No lead persistence** required for now; agent collects details in conversation only.

## Useful Realtime data-channel events

Listen on `dc.onmessage` and branch on `event.type`:

| Event | Use |
|-------|-----|
| `session.created` | Session ready |
| `input_audio_buffer.speech_started` | User started speaking (show "listening") |
| `input_audio_buffer.speech_stopped` | User stopped (show "thinking") |
| `response.audio_transcript.delta` | Streaming agent text |
| `response.audio_transcript.done` | Full agent utterance text |
| `conversation.item.input_audio_transcription.completed` | User speech transcript |
| `response.done` | Agent finished turn |

## React hook sketch

```typescript
// useVoiceAgent.ts — give this to Cursor to flesh out
export function useVoiceAgent(backendUrl: string) {
  const [status, setStatus] = useState<"idle"|"connecting"|"live"|"ended">("idle");
  const [transcript, setTranscript] = useState<{ role: "user"|"agent"; text: string }[]>([]);

  async function start(opts: { language: string; context: string }) {
    setStatus("connecting");
    // 1. fetch token from ${backendUrl}/api/session/token
    // 2. setup RTCPeerConnection + data channel as above
    // 3. setStatus("live")
  }

  function stop() {
    // stop mic tracks, pc.close(), remove keydown listener, setStatus("ended")
  }

  // While status === "live", add window keydown → stop() on any key

  return { status, transcript, start, stop };
}
```

## Flutter notes

- Use package: `flutter_webrtc`
- Same flow: HTTP token from backend → `RTCPeerConnection` → POST SDP to `https://api.openai.com/v1/realtime/calls`
- Data channel name must be exactly `oai-events`
- For mobile, request microphone permission before `getUserMedia` equivalent
- CORS does not apply to mobile native apps; only web builds need backend CORS

## Environment

Backend `.env`:

```
OPENAI_API_KEY=sk-...
OPENAI_REALTIME_MODEL=gpt-realtime
OPENAI_REALTIME_VOICE=marin
CORS_ORIGINS=http://localhost:3000,http://localhost:5173
CLIENT_SECRET_TTL_SECONDS=600
```

## Agent voice rules (already in system prompt)

- Questions: **5–10 words**, one per turn
- Answers: **10–15 words**
- Max **20 words** per reply
- Professional, no filler praise, no re-greeting every turn

## Security checklist

- Never expose `OPENAI_API_KEY` in frontend or Flutter app bundle
- Ephemeral tokens expire (~10 min default); refresh on new call
- Use HTTPS in production for backend
- Restrict `CORS_ORIGINS` to your real frontend domains in production
