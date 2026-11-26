/** The diagnostic page and production dashboard share one media and confirmation lifecycle. */
async function post(path, token, body, signal) {
  const headers = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = 'Bearer ' + token;
  const response = await fetch('/api/voice/' + path, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
    signal,
    cache: 'no-store',
    keepalive: path === 'end',
  });
  if (!response.ok)
    throw new Error(
      response.status === 429
        ? 'The clinic line is busy. Try again shortly.'
        : 'Voice ' + path + ' failed (HTTP ' + response.status + ').',
    );
  return response;
}
function gathered(pc, signal) {
  return new Promise((resolve, reject) => {
    const finish = (error) => {
      clearTimeout(timer);
      pc.removeEventListener('icegatheringstatechange', check);
      signal.removeEventListener('abort', cancel);
      if (error) reject(error);
      else resolve();
    };
    const check = () => {
      if (pc.iceGatheringState === 'complete') finish();
    };
    const cancel = () => finish(new Error('Call ended.'));
    const timer = setTimeout(() => finish(new Error('Network negotiation timed out.')), 15000);
    pc.addEventListener('icegatheringstatechange', check);
    signal.addEventListener('abort', cancel, { once: true });
    if (signal.aborted) cancel();
    else check();
  });
}
function cue(context, frequency, seconds) {
  if (context.state !== 'running') return;
  const tone = context.createOscillator(),
    gain = context.createGain(),
    at = context.currentTime;
  tone.frequency.value = frequency;
  gain.gain.setValueAtTime(0, at);
  gain.gain.linearRampToValueAtTime(0.035, at + 0.018);
  gain.gain.exponentialRampToValueAtTime(0.0001, at + seconds);
  tone.connect(gain);
  gain.connect(context.destination);
  tone.onended = () => {
    tone.disconnect();
    gain.disconnect();
  };
  tone.start(at);
  tone.stop(at + seconds);
}
export class VoiceSession {
  constructor(emit, cues = true) {
    this.emit = emit;
    this.cues = cues;
    this.active = true;
    this.abort = new AbortController();
    this.remote = new Audio();
    this.remote.autoplay = true;
    this.remote.playsInline = true;
    this.pagehide = () => this.end('Call ended', false);
    window.addEventListener('pagehide', this.pagehide);
  }
  state(phase, text) {
    this.emit({ type: 'state', phase, text });
  }
  send(type, id) {
    if (this.channel?.readyState === 'open') this.channel.send(JSON.stringify({ type, id }));
  }
  clearClip() {
    clearTimeout(this.ackTimer);
    this.clipId = null;
    if (this.clip) {
      this.clip.onended = null;
      try {
        this.clip.stop();
      } catch {}
      this.clip.disconnect();
      this.clip = null;
    }
    this.remote.muted = false;
  }
  async readback(msg) {
    this.clearClip();
    this.clipId = msg.id;
    this.remote.muted = true;
    try {
      const r = await post('readback', this.token, { id: msg.id }, this.abort.signal);
      const buffer = await this.audio.decodeAudioData(await r.arrayBuffer());
      if (!this.active || this.clipId !== msg.id) return;
      const clip = this.audio.createBufferSource();
      clip.buffer = buffer;
      clip.connect(this.audio.destination);
      clip.connect(this.analysis);
      this.clip = clip;
      // Some audio devices queue the final buffer before its wall-clock duration elapses.
      // Acknowledge only after both end-of-playback and the full measured duration.
      const finishAt = performance.now() + buffer.duration * 1000;
      const acknowledge = () => {
        if (!this.active || this.clipId !== msg.id) return;
        const remaining = finishAt - performance.now();
        if (remaining > 0) {
          this.ackTimer = setTimeout(acknowledge, Math.ceil(remaining));
          return;
        }
        this.clipId = null;
        this.remote.muted = false;
        this.send('readback-ended', msg.id);
      };
      clip.onended = () => {
        if (!this.active || this.clipId !== msg.id) return;
        this.clip = null;
        clip.disconnect();
        acknowledge();
      };
      this.emit({ type: 'transcript', role: 'assistant', text: msg.text });
      clip.start();
    } catch {
      if (!this.active || this.clipId !== msg.id) return;
      this.clearClip();
      this.send('readback-failed', msg.id);
      this.emit({ type: 'notice', text: 'Confirmation audio failed. Ask the assistant to repeat.' });
    }
  }
  receive(data) {
    if (!this.active) return;
    let msg;
    try {
      msg = JSON.parse(data);
    } catch {
      return;
    }
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'ready') {
      clearTimeout(this.deadline);
      clearInterval(this.ring);
      if (!this.ready) {
        this.ready = true;
        this.state('connected', 'Connected');
      }
    } else if (msg.type === 'readback' && typeof msg.id === 'string') void this.readback(msg);
    else if (msg.type === 'stop-readback') {
      if (this.clipId === msg.id) this.clearClip();
    } else if (msg.type === 'error') this.end(msg.text || 'The call ended unexpectedly.');
    else if (['partial', 'transcript', 'notice', 'lookup', 'receipt'].includes(msg.type)) this.emit(msg);
  }
  setMuted(muted) {
    const track = this.mic?.getAudioTracks()[0];
    if (!track || !this.active) return false;
    track.enabled = !muted;
    return true;
  }
  async start() {
    this.state('permission', 'Allow microphone access');
    try {
      if (!navigator.mediaDevices?.getUserMedia)
        throw new Error('Open the clinic using HTTPS or localhost to use your microphone.');
      this.audio = new AudioContext();
      await this.audio.resume();
      if (!this.active) return;
      const mic = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        video: false,
      });
      if (!this.active) {
        mic.getTracks().forEach((t) => t.stop());
        return;
      }
      this.mic = mic;
      mic.getAudioTracks()[0].onended = () => this.end('Microphone disconnected.');
      this.analysis = this.audio.createAnalyser();
      this.analysis.fftSize = 512;
      this.micSource = this.audio.createMediaStreamSource(mic);
      this.micSource.connect(this.analysis);
      this.state('connecting', 'Connecting');
      const ring = () => {
        if (this.cues) {
          cue(this.audio, 440, 0.25);
          cue(this.audio, 523.25, 0.25);
        }
      };
      ring();
      this.ring = setInterval(ring, 2100);
      this.deadline = setTimeout(() => this.end('Connection timed out. Try a new call.'), 55000);
      const session = await (await post('start', null, {}, this.abort.signal)).json();
      if (!this.active) {
        void post('end', session.token, {}).catch(() => {});
        return;
      }
      this.token = session.token;
      const pc = new RTCPeerConnection({ iceServers: session.iceServers });
      this.pc = pc;
      pc.addTrack(mic.getAudioTracks()[0], mic);
      pc.ontrack = (event) => {
        if (!this.active) return;
        const stream = new MediaStream([event.track]);
        this.remote.srcObject = stream;
        this.remoteSource = this.audio.createMediaStreamSource(stream);
        this.remoteSource.connect(this.analysis);
        void this.remote.play().catch(() => this.end('Audio playback was blocked. Start a new call.'));
      };
      pc.onconnectionstatechange = () => {
        if (['failed', 'closed'].includes(pc.connectionState)) this.end('Call ended');
      };
      const channel = pc.createDataChannel('clinic');
      this.channel = channel;
      channel.onmessage = (event) => this.receive(event.data);
      channel.onclose = () => this.end('Call ended');
      channel.onopen = () => {
        if (this.active)
          this.ping = setInterval(() => {
            if (channel.readyState === 'open') channel.send('ping');
          }, 1000);
      };
      await pc.setLocalDescription(await pc.createOffer());
      await gathered(pc, this.abort.signal);
      const answer = await (
        await post('offer', this.token, pc.localDescription.toJSON(), this.abort.signal)
      ).json();
      if (this.active) await pc.setRemoteDescription({ type: answer.type, sdp: answer.sdp });
    } catch (err) {
      this.end(
        err.name === 'NotAllowedError'
          ? 'Microphone permission was denied. Allow it in your browser and try again.'
          : err.name === 'NotFoundError'
            ? 'No microphone was found. Connect one and try again.'
            : err.message || 'Unable to start the call.',
      );
    }
  }
  end(message = 'Call ended', sound = true) {
    if (!this.active) return;
    this.active = false;
    window.removeEventListener('pagehide', this.pagehide);
    clearInterval(this.ping);
    clearInterval(this.ring);
    clearTimeout(this.deadline);
    this.abort.abort();
    this.clearClip();
    if (this.token) void post('end', this.token, {}).catch(() => {});
    this.pc?.close();
    this.mic?.getTracks().forEach((track) => track.stop());
    this.remote.pause();
    this.remote.srcObject = null;
    this.micSource?.disconnect();
    this.remoteSource?.disconnect();
    this.analysis?.disconnect();
    if (this.audio && this.audio.state !== 'closed') {
      if (this.cues && sound && this.audio.state === 'running') {
        cue(this.audio, 294, 0.14);
        setTimeout(() => this.audio.close().catch(() => {}), 180);
      } else void this.audio.close().catch(() => {});
    }
    this.state('ended', message);
  }
}
