import { readFile } from 'node:fs/promises';
import { expect, test } from 'playwright/test';

test('a second tab sees only confirmed bookings and cancellations', async ({
  page,
  context,
  request,
  baseURL,
}) => {
  // This generated speech sample exercises Silero. The scripted STT controls the words in each turn.
  const speech = await readFile(new URL('./fixtures/caller.wav', import.meta.url), 'base64');
  await context.route('**/*', (route) => {
    const local = new URL(route.request().url()).origin === baseURL;
    return local ? route.continue() : route.abort();
  });
  await page.addInitScript((encoded) => {
    let mic;
    let audio;
    let sample;
    const nativeSend = RTCDataChannel.prototype.send;
    const openChannel = RTCPeerConnection.prototype.createDataChannel;
    window.offeredSlots = [];
    RTCPeerConnection.prototype.createDataChannel = function (...args) {
      const channel = openChannel.apply(this, args);
      channel.addEventListener('message', ({ data }) => {
        if (typeof data !== 'string' || !data.startsWith('{')) return;
        const message = JSON.parse(data);
        if (message.type === 'lookup') window.offeredSlots = message.options.map((slot) => slot.slot_id);
      });
      return channel;
    };
    window.confirmationsPlayed = 0;
    RTCDataChannel.prototype.send = function (payload) {
      nativeSend.call(this, payload);
      if (
        typeof payload === 'string' &&
        payload.startsWith('{') &&
        JSON.parse(payload).type === 'readback-ended'
      ) {
        window.confirmationsPlayed += 1;
      }
    };
    navigator.mediaDevices.getUserMedia = async () => {
      audio = new AudioContext();
      await audio.resume();
      sample = await audio.decodeAudioData(Uint8Array.from(atob(encoded), (c) => c.charCodeAt(0)).buffer);
      mic = audio.createMediaStreamDestination();
      window.testMic = mic.stream.getAudioTracks()[0];
      return mic.stream;
    };
    window.speak = () => {
      const source = audio.createBufferSource();
      source.buffer = sample;
      source.connect(mic);
      return new Promise((resolve) => {
        source.onended = () => {
          source.disconnect();
          resolve();
        };
        source.start();
      });
    };
  }, speech);

  const schedule = await (await request.get('/api/schedule')).json();
  const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(
    schedule.as_of_utc * 1000,
  );
  const target = schedule.available_slots.find(
    (s) => s.doctor_id === 'dev-shah' && s.time_slot === '10:30' && s.date > today,
  );
  expect(target).toBeTruthy();
  const observer = await context.newPage();
  await Promise.all([page.goto('/'), observer.goto('/')]);
  await expect(observer.getByText('Live schedule', { exact: true })).toBeVisible();
  const dateLabel = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'UTC',
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
  }).format(new Date(target.date + 'T12:00:00Z'));
  await observer.getByRole('button', { name: dateLabel, exact: true }).click();
  const slot = observer.getByRole('button', {
    name: 'Call about Dr Dev Shah at 10:30 IST on ' + target.date,
  });
  const bookings = observer.locator('.booking-list li');
  await expect(slot).toBeVisible();

  await page.getByRole('button', { name: 'Try call', exact: true }).click();
  await expect(page.locator('.call-state')).toContainText('Connected', { timeout: 35_000 });
  await page.getByRole('button', { name: 'Mute', exact: true }).click();
  expect(await page.evaluate(() => window.testMic.enabled)).toBe(false);
  await page.getByRole('button', { name: 'Unmute', exact: true }).click();

  const speak = () => page.evaluate(() => window.speak());
  const sayYesAfterPlayback = async (count) => {
    await expect.poll(() => page.evaluate(() => window.confirmationsPlayed)).toBe(count);
    await speak();
  };
  await speak();
  await expect(page.getByText('Ten thirty is available.', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => window.offeredSlots)).toContain(target.slot_id);
  await speak();
  await expect(page.getByText(/^Before I book,/)).toBeVisible();
  await expect(slot).toBeVisible();
  await expect(bookings).toHaveCount(0);
  await sayYesAfterPlayback(1);
  const booked = page.locator('.receipt').filter({ hasText: 'Appointment booked' });
  await expect(booked).toBeVisible();
  await expect(slot).toHaveCount(0);
  await expect(bookings).toHaveCount(1);
  const reference = (await booked.locator('small').innerText()).replace(/^Reference\s+/, '');
  expect(reference).toMatch(/^[A-Z0-9]{10}$/);
  const publicSnapshot = await (await request.get('/api/schedule')).text();
  for (const privateValue of [reference, 'Demo Guest', '2025550123']) {
    expect(publicSnapshot).not.toContain(privateValue);
  }

  await expect(page.getByText('Your appointment is booked.', { exact: true })).toBeVisible();
  await speak();
  await expect(page.getByText(/^Before I cancel,/)).toBeVisible();
  await expect(bookings).toHaveCount(1);
  await sayYesAfterPlayback(2);
  const cancelled = page.locator('.receipt').filter({ hasText: 'Appointment cancelled' });
  await expect(cancelled).toContainText(reference);
  await expect(slot).toBeVisible();
  await expect(bookings).toHaveCount(0);
  await page.getByRole('button', { name: 'End call', exact: true }).click();
  await expect(page.locator('.call-state')).toContainText('Call ended');
  expect(await page.evaluate(() => window.testMic.readyState)).toBe('ended');
});
