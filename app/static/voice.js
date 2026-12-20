// Live voice through OpenAI's Agents SDK (@openai/agents-realtime, vendored in ./vendor), using its WebRTC
// transport on its own: the SDK owns the connection, the audio and the order of response requests. The
// service detects when the user has finished, transcribes, and reads our text aloud; WebRTC gives the
// browser's echo cancellation the assistant's audio, so it does not hear itself. It never answers by itself:
// what to say, and when, is decided in app.js, and every reply comes from the LangGraph agent.
import { api } from "./api.js";
import { OpenAIRealtimeWebRTC } from "./vendor/openai-agents-realtime/openai-realtime-agents.mjs";

const QUIET_LIMIT = 3 * 60_000; // hang up after this long without speech, so an open tab doesn't keep billing
const DUCK_LIMIT = 15_000; // turned down while the user talks; turn it back up if their words never arrive

export class Voice {
  on = false; connecting = false; muted = false; speaking = false; level = 0;
  #rtc; #mic; #ctx; #quiet; #duck; #audio = new Audio();
  #turns = new Map(); // item id -> {text, done}, in spoken order
  #say = 0; #response = null; // the reply being read aloud: its number here, and its id at OpenAI

  get hearing() { return this.#turns.size > 0; } // words are still on their way

  // handlers: started(), partial(text), sentence(text) ("" if it was only noise), interrupted(), change(), error(kind)
  constructor(handlers) { this.h = handlers; this.#audio.autoplay = true; }

  async start() {
    this.connecting = true; this.h.change();
    try {
      // Our own microphone stream, so the level meter can read it; the SDK sends it.
      this.#mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
        .catch((e) => { throw new Error(e.name === "NotFoundError" ? "nomic" : "blocked"); });
      const res = await api("voice", { method: "POST" }).catch(() => { throw new Error("network"); });
      if (!res.ok) throw new Error(res.status === 503 ? "nokey" : "network");
      const { key, model, config } = await res.json();
      if (!this.connecting) throw new Error("stopped");
      const rtc = this.#rtc = new OpenAIRealtimeWebRTC({ model, mediaStream: this.#mic, audioElement: this.#audio });
      rtc.on("*", (e) => { if (rtc === this.#rtc) this.#event(e); });
      rtc.on("connection_change", (s) => { if (rtc === this.#rtc && s === "disconnected" && this.on) this.#fail(); });
      await rtc.connect({ apiKey: key, model, initialSessionConfig: config })
        .catch((e) => { throw new Error(rtc === this.#rtc ? "network" : "stopped", { cause: e }); });
      if (rtc !== this.#rtc) throw new Error("stopped");
      this.on = true; this.#meter(); this.#heard();
    } catch (e) { if (e.message !== "stopped") this.stop(); throw e; }
    finally { this.connecting = false; this.h.change(); }
  }

  #event(e) {
    const id = e.item_id, kind = e.type.replace("conversation.item.input_audio_transcription.", "transcript.");
    if (kind === "input_audio_buffer.speech_started") {
      this.#heard(); this.#turns.set(id, { text: "", done: false });
      if (this.speaking) { // it may be a cough: turn down now, stop once there are words
        this.#audio.volume = 0.25;
        clearTimeout(this.#duck); this.#duck = setTimeout(() => { this.#audio.volume = 1; }, DUCK_LIMIT);
      }
      this.h.started();
    } else if (kind === "transcript.delta") {
      const t = this.#turns.get(id) ?? this.#turns.set(id, { text: "", done: false }).get(id);
      t.text += e.delta;
      if (!t.text.trim()) return;
      if (this.speaking) { this.hush(); this.h.interrupted(); }
      this.h.partial([...this.#turns.values()].map((x) => x.text.trim()).join(" ").trim());
    } else if (kind === "transcript.completed" || kind === "transcript.failed") {
      const t = this.#turns.get(id) ?? this.#turns.set(id, {}).get(id);
      t.text = (e.transcript ?? "").replace(/\s+/g, " ").trim(); t.done = true;
      clearTimeout(this.#duck); this.#audio.volume = 1;
      // Transcripts can finish out of order; hand them over in the order they were spoken.
      for (const [key, turn] of this.#turns) { if (!turn.done) break; this.#turns.delete(key); this.h.sentence(turn.text); }
    } else if (kind === "response.created") {
      if (this.speaking && e.response.metadata?.say === String(this.#say)) this.#response = e.response.id;
      else this.#cancel(e.response.id); // replaced before it began: the SDK sends queued requests in order
    } else if (kind === "response.done" && e.response.id === this.#response && e.response.status !== "completed") {
      this.#spoken(); // failed or cut short: no more audio is coming
    } else if ((kind === "output_audio_buffer.stopped" || kind === "output_audio_buffer.cleared") && e.response_id === this.#response) {
      this.#spoken(); // the reply has finished playing
    } else if (kind === "error") {
      // Cancelling a reply that had already finished is harmless; any other error may be our request to speak.
      if (e.error?.code === "response_cancel_not_active") return;
      console.warn("voice:", e.error?.message ?? e.error);
      if (this.speaking && !this.#response) this.#spoken(); // the request to speak never started
    }
  }

  #spoken() { this.speaking = false; this.#response = null; this.#heard(); this.h.change(); }
  #heard() { clearTimeout(this.#quiet); this.#quiet = setTimeout(() => { this.stop(); this.h.error("quiet"); }, QUIET_LIMIT); }
  #fail() { this.stop(); this.h.error("network"); }

  #meter() {
    const ctx = this.#ctx = new AudioContext(), analyser = ctx.createAnalyser(); analyser.fftSize = 512;
    ctx.createMediaStreamSource(this.#mic).connect(analyser);
    const buf = new Uint8Array(analyser.fftSize);
    const tick = () => {
      if (ctx !== this.#ctx) return;
      analyser.getByteTimeDomainData(buf);
      let sum = 0; for (const v of buf) sum += (v - 128) ** 2;
      this.level = this.muted ? 0 : Math.min(1, Math.sqrt(sum / buf.length) / 28);
      requestAnimationFrame(tick);
    };
    tick();
  }

  // Read a reply aloud. Out of band ("conversation: none"), so the speech model only ever sees this text.
  // The SDK holds the request until any reply being cancelled has stopped, so two never overlap.
  say(text) {
    if (!this.#rtc || this.#rtc.status !== "connected") return;
    this.hush(); this.speaking = true; this.#say++; this.#audio.volume = 1;
    this.#rtc.sendEvent({ type: "response.create", response: { conversation: "none", input: [], output_modalities: ["audio"], metadata: { say: String(this.#say) },
      instructions: "You are a text-to-speech engine with a warm, brisk voice. Read the text between the tags aloud exactly, word for word, in its own language. Add nothing and answer nothing.\n<text>" + text + "</text>" } });
    this.h.change();
  }

  hush() {
    if (!this.speaking) return;
    this.speaking = false; this.#audio.volume = 1; clearTimeout(this.#duck);
    this.#cancel(this.#response); this.#response = null;
    this.h.change();
  }

  // Stop one reply and the audio not yet played. By id: replies made outside the conversation can't be
  // cancelled without it, so the SDK's interrupt() (which sends no id) doesn't reach them.
  #cancel(id) {
    if (this.#rtc?.status !== "connected") return;
    if (id) this.#rtc.sendEvent({ type: "response.cancel", response_id: id });
    this.#rtc.sendEvent({ type: "output_audio_buffer.clear" });
  }

  mute(m) { this.muted = m; this.#rtc?.mute(m); this.h.change(); }

  stop() {
    this.on = this.connecting = this.muted = this.speaking = false; this.level = 0; this.#response = null; this.#turns.clear();
    clearTimeout(this.#quiet); clearTimeout(this.#duck);
    const rtc = this.#rtc; this.#rtc = null; rtc?.close();
    this.#mic?.getTracks().forEach((t) => t.stop()); this.#mic = null; this.#audio.srcObject = null;
    this.#ctx?.close(); this.#ctx = null;
    this.h.change();
  }
}
