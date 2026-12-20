// Live voice over one WebRTC connection to OpenAI Realtime. The service detects when the user has finished,
// transcribes, and reads our text aloud. WebRTC gives the browser's echo cancellation the assistant's audio,
// so it does not hear itself. What to say, and when, is decided in app.js.
import { api } from "./api.js";

const QUIET_LIMIT = 3 * 60_000; // hang up after this long without speech, so an open tab doesn't keep billing
const SILENT_END = 4000; // "Speaking…" ends once no sound has come for this long, whatever events did or didn't arrive
const DUCK_LIMIT = 2500; // a noise turned the reply down; turn it back up if no words follow

export class Voice {
  on = false; connecting = false; muted = false; speaking = false; level = 0;
  #pc; #dc; #mic; #ctx; #quiet; #duck; #audio = new Audio();
  #out = null; #lastSound = 0; // the reply's audio, measured, and when it last made a sound
  #turns = new Map(); // item id -> {text, done}, in spoken order
  #say = 0; #response = null;

  get hearing() { return this.#turns.size > 0; } // words are still on their way

  // handlers: started(), partial(text), sentence(text) ("" if it was only noise), interrupted(), change(), error(kind)
  constructor(handlers) { this.h = handlers; this.#audio.autoplay = true; }

  async start() {
    this.connecting = true; this.h.change();
    try {
      this.#mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
        .catch((e) => { throw new Error(e.name === "NotFoundError" ? "nomic" : "blocked"); });
      const pc = this.#pc = new RTCPeerConnection();
      pc.ontrack = (e) => { this.#audio.srcObject = e.streams[0]; this.#listenOut(); };
      pc.onconnectionstatechange = () => { if (pc === this.#pc && pc.connectionState === "failed") this.#fail(); };
      this.#mic.getTracks().forEach((t) => pc.addTrack(t, this.#mic));
      const dc = this.#dc = pc.createDataChannel("oai-events");
      dc.onmessage = (e) => { if (dc === this.#dc) this.#event(JSON.parse(e.data)); };
      dc.onclose = () => { if (dc === this.#dc && this.on) this.#fail(); };
      const opened = new Promise((ok, no) => { dc.onopen = ok; setTimeout(() => no(new Error("network")), 15000); });
      opened.catch(() => {});
      await pc.setLocalDescription(await pc.createOffer());
      const res = await api("voice", { method: "POST", headers: { "content-type": "application/sdp" }, body: pc.localDescription.sdp })
        .catch(() => { throw new Error("network"); });
      if (!res.ok) throw new Error(res.status === 503 ? "nokey" : "network");
      const sdp = await res.text();
      if (pc !== this.#pc) throw new Error("stopped");
      await pc.setRemoteDescription({ type: "answer", sdp });
      await opened;
      if (pc !== this.#pc) throw new Error("stopped");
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
      if (e.response.metadata?.say === String(this.#say) && this.speaking) this.#response = e.response.id;
      else this.#send({ type: "response.cancel", response_id: e.response.id }); // replaced before it began
    } else if (kind === "response.done" && e.response.id === this.#response) {
      this.#response = null;
      if (e.response.status !== "completed") this.#spoken(); // failed, cancelled or cut short: no more audio is coming
    } else if (kind === "output_audio_buffer.stopped" || kind === "output_audio_buffer.cleared") { if (!this.#response) this.#spoken(); }
    else if (kind === "error") { console.warn("voice:", e.error?.message); if (this.speaking && !this.#response) this.#spoken(); }
  }

  #send(event) { if (this.#dc?.readyState === "open") this.#dc.send(JSON.stringify(event)); }
  #spoken() { this.speaking = false; this.#heard(); this.h.change(); }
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
      this.#watchOut();
      requestAnimationFrame(tick);
    };
    this.#listenOut();
    tick();
  }

  // Measure the reply's own audio. Events can go missing or arrive out of order; silence is the ground truth.
  #listenOut() {
    const stream = this.#audio.srcObject;
    if (!this.#ctx || !stream || this.#out?.stream === stream) return;
    const analyser = this.#ctx.createAnalyser(); analyser.fftSize = 512;
    this.#ctx.createMediaStreamSource(stream).connect(analyser);
    this.#out = { stream, analyser, buf: new Uint8Array(analyser.fftSize) };
  }

  #watchOut() {
    if (!this.speaking) return;
    const now = performance.now();
    if (this.#out) {
      this.#out.analyser.getByteTimeDomainData(this.#out.buf);
      if (this.#out.buf.some((v) => Math.abs(v - 128) > 2)) this.#lastSound = now;
    }
    if (now - this.#lastSound > SILENT_END) {
      if (this.#response) this.#send({ type: "response.cancel", response_id: this.#response });
      this.#response = null; this.#spoken();
    }
  }

  // Read a reply aloud. Out of band ("conversation: none"), so the speech model only ever sees this text.
  say(text) {
    this.hush(); this.speaking = true; this.#say++; this.#audio.volume = 1; this.#lastSound = performance.now();
    this.#send({ type: "response.create", response: { conversation: "none", input: [], output_modalities: ["audio"], metadata: { say: String(this.#say) },
      instructions: "You are a text-to-speech engine with a warm, brisk voice. Read the text between the tags aloud exactly, word for word, in its own language. Add nothing and answer nothing.\n<text>" + text + "</text>" } });
    this.h.change();
  }

  hush() {
    if (!this.speaking) return;
    this.speaking = false; this.#audio.volume = 1;
    if (this.#response) this.#send({ type: "response.cancel", response_id: this.#response });
    this.#response = null;
    this.#send({ type: "output_audio_buffer.clear" });
    this.h.change();
  }

  mute(m) { this.muted = m; this.#mic?.getAudioTracks().forEach((t) => (t.enabled = !m)); this.h.change(); }

  stop() {
    this.on = this.muted = this.speaking = false; this.level = 0; this.#response = null; this.#turns.clear(); clearTimeout(this.#quiet);
    const pc = this.#pc; this.#pc = this.#dc = null; pc?.close();
    this.#mic?.getTracks().forEach((t) => t.stop()); this.#mic = null; this.#audio.srcObject = null;
    this.#ctx?.close(); this.#ctx = null; this.#out = null; clearTimeout(this.#duck);
    this.h.change();
  }
}
