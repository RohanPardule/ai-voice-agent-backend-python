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

**Request body (all optional — leave empty for voice-only flow):**

```json
{}
```

The AI will ask for language and service by voice. Do **not** pass `language` or `context` from the client unless you have a special override.

Optional override example:

```json
{
  "language": "en",
  "voice": "marin"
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

The AI handles language and service selection by voice. **No client-side pickers needed.**

---

## Recommended client flow (WebRTC + ephemeral token)

### Step 1 — Get token from your backend

```javascript
const BACKEND = "http://localhost:8000";

const tokenRes = await fetch(`${BACKEND}/api/session/token`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    user_id: getUserId(),  // stable id from localStorage — loads memory if Firebase enabled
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

### Step 3 — AI greets first + tool calls (required)

**Turn-taking:** Backend uses `server_vad` + `create_response: true` so after you stop speaking the AI should reply on its own. Do **not** set `turn_detection` to `null` or `create_response: false` in a frontend `session.update`.

When the data channel opens, trigger the agent to speak first. **Do not** send a fake user message.

```javascript
dc.onopen = () => {
  dc.send(JSON.stringify({
    type: "response.create",
    response: {
      instructions: "Say exactly: Hello, welcome to Radisson Hotel Goa. In which language would you like to continue? Do not narrate any process.",
    },
  }));
};
```

### Handle LangChain catalog tools (MongoDB) — REQUIRED for low latency

**Why you hear silence, then “hello” unlocks the answer:**  
After a tool runs, OpenAI will **not** speak until the frontend sends `response.create`. If you only send `function_call_output` and skip `response.create`, the AI keeps listening. When you later say “hello”, VAD fires a response and it finally speaks the old room/property result.

**Do this every time tools finish:**

```javascript
dc.onmessage = async (e) => {
  const event = JSON.parse(e.data);

  // Do NOT response.cancel on function_call — it can drop the turn and cause
  // silence until the guest says "hello". Just run the tool and speak.

  if (event.type === "response.function_call_arguments.done") {
    const toolRes = await fetch(`${BACKEND}/api/tools/execute`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: event.name,
        arguments: event.arguments,
      }),
    });
    const { result } = await toolRes.json();

    dc.send(JSON.stringify({
      type: "conversation.item.create",
      item: {
        type: "function_call_output",
        call_id: event.call_id,
        output: JSON.stringify(result ?? { ok: false }),
      },
    }));

    // REQUIRED — without this, AI stays silent until the next user utterance
    dc.send(JSON.stringify({
      type: "response.create",
      response: {
        instructions:
          "Answer the guest's last question NOW using tool results. " +
          "Do not wait for another prompt. No Hello/हैलो. No searching/waiting lines. " +
          "Short receptionist answer + at most one question.",
      },
    }));
  }
};
```

Checklist:
1. `function_call_arguments.done` → `POST /api/tools/execute`
2. Immediately `conversation.item.create` with `function_call_output`
3. Immediately `response.create` (this is what makes it speak)
4. Do **not** rely on the guest saying hello to “unlock” the answer

Wait for `session.created` before the opening greeting `response.create` if needed:

```javascript
dc.onmessage = (e) => {
  const event = JSON.parse(e.data);
  if (event.type === "session.created" && !greetingSent) {
    greetingSent = true;
    dc.send(JSON.stringify({ type: "response.create" }));
  }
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
  voice: "marin",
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

1. **Pre-call screen**: single **Start call** button only — no language or service selectors.
2. **Call screen**: mic, mute, end call, optional live transcript.
3. **AI greets first**: on `dc.onopen` or `session.created`, send `response.create` with Radisson greeting.
4. **Tool bridge**: on `response.function_call_arguments.done` → `POST /api/tools/execute` → send `function_call_output` back on data channel.
5. **Backend hangup**: save `call_id` → WebSocket `/api/calls/{call_id}/events` → on `{type:"hangup"}` call `endCall()`.
6. **Transcripts**: save to `POST /api/calls/{call_id}/messages` (MongoDB conversations + optional Firebase).

---

## Firebase memory (chat + user details)

When Firebase is configured on the backend, the AI remembers returning users across calls.

### Setup (backend)

1. Firebase Console → create project → enable **Firestore**
2. Project settings → Service accounts → **Generate new private key**
3. Save as `firebase-service-account.json` (local, never commit)
4. Add to `.env`:

```
FIREBASE_CREDENTIALS_PATH=./firebase-service-account.json
FIREBASE_MEMORY_MESSAGE_LIMIT=20
```

Check: `GET /health` → `"firebase": "enabled"`

### Firestore structure

```
users/{user_id}
  name, email, phone, company, service, budget, ...

users/{user_id}/messages/{message_id}
  call_id, role, text, created_at

users/{user_id}/calls/{call_id}
  started_at, ended_at, status
```

### Frontend — stable user id

```javascript
function getUserId() {
  let id = localStorage.getItem("innowrap_user_id");
  if (!id) {
    id = crypto.randomUUID();
    localStorage.setItem("innowrap_user_id", id);
  }
  return id;
}
```

Pass `user_id` when starting a call. Backend injects previous profile + last 20 messages into the AI prompt automatically.

### Frontend — save messages during call

On Realtime data-channel events, POST each completed line:

```javascript
async function saveMessage(callId, userId, role, text) {
  await fetch(`${BACKEND}/api/calls/${callId}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, role, text }),
  });
}

// User finished speaking
if (event.type === "conversation.item.input_audio_transcription.completed") {
  await saveMessage(callId, userId, "user", event.transcript);
}

// Agent finished speaking
if (event.type === "response.audio_transcript.done") {
  await saveMessage(callId, userId, "agent", event.transcript);
}
```

### Frontend — save user details when collected

When the user shares name, email, company, etc. (from transcript or a form):

```javascript
await fetch(`${BACKEND}/api/users/${userId}/profile`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    name: "Rohan",
    email: "rohan@company.com",
    company: "Acme Corp",
    service: "Flutter app development",
  }),
});
```

### API reference

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/calls/{call_id}/messages` | Save transcript line |
| POST | `/api/users/{user_id}/profile` | Save/update lead fields |
| GET | `/api/users/{user_id}/memory` | Read profile + recent chats |

### On hangup

```javascript
await fetch(`${BACKEND}/api/calls/${callId}/hangup?user_id=${userId}`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ reason: "Call completed" }),
});
```

---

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

  async function start() {
    const userId = getUserId();
    setStatus("connecting");
    // 1. POST /api/session/token with { user_id: userId }
    // 2. setup RTCPeerConnection + data channel
    // 3. response.create on connect — AI greets and asks language
    // 4. on transcript events → POST /api/calls/{callId}/messages
    // 5. setStatus("live")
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
FIREBASE_CREDENTIALS_PATH=./firebase-service-account.json
FIREBASE_MEMORY_MESSAGE_LIMIT=20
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
