import test from 'node:test';
import assert from 'node:assert/strict';
import { VoiceSession } from '../../backend/voice/web/session.js';

// Drive the browser API boundary with an audio device that signals its final buffer early.
function fixture(t) {
  const callbacks = [];
  let clip;
  const session = Object.create(VoiceSession.prototype);
  Object.assign(session, {
    active: true,
    remote: { muted: false },
    token: 'local-test',
    abort: new AbortController(),
    audio: {
      decodeAudioData: async () => ({ duration: 0.12 }),
      destination: {},
      createBufferSource: () => {
        clip = { connect() {}, disconnect() {}, start() {}, stop() {} };
        return clip;
      },
    },
    analysis: {},
    emit: (event) => callbacks.push(event),
    send: (type, id) => callbacks.push({ type, id }),
  });
  t.mock.method(globalThis, 'fetch', async () => new Response(new Uint8Array(32)));
  return { session, callbacks, ended: () => clip.onended() };
}
test('an early device callback waits for the full read-back before acknowledgement', async (t) => {
  const { session, callbacks, ended } = fixture(t);
  await session.readback({ id: 'test-prompt', text: 'Read-back fixture' });
  ended();
  assert.equal(callbacks.filter((e) => e.type === 'readback-ended').length, 0);
  await new Promise((resolve) => setTimeout(resolve, 180));
  assert.deepEqual(callbacks.at(-1), { type: 'readback-ended', id: 'test-prompt' });
  assert.equal(session.remote.muted, false);
});
test('interrupted read-back cancels a queued playback acknowledgement', async (t) => {
  const { session, callbacks, ended } = fixture(t);
  await session.readback({ id: 'test-prompt', text: 'Read-back fixture' });
  ended();
  session.receive(JSON.stringify({ type: 'stop-readback', id: 'test-prompt' }));
  await new Promise((resolve) => setTimeout(resolve, 180));
  assert.equal(callbacks.filter((e) => e.type === 'readback-ended').length, 0);
  assert.equal(session.remote.muted, false);
});
