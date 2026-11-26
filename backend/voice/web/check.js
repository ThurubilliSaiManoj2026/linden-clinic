import { VoiceSession } from './session.js';

const el = (id) => document.getElementById(id);
let active;
function line(role, text) {
  const row = document.createElement('li'),
    speaker = document.createElement('strong');
  speaker.textContent = role + ' · ';
  row.append(speaker, document.createTextNode(text));
  el('transcript').append(row);
}
function receive(event) {
  if (event.type === 'state') {
    el('state').textContent = event.text;
    const ended = event.phase === 'ended';
    el('start').disabled = !ended;
    el('end').disabled = ended;
    if (ended) {
      active = undefined;
      el('partial').textContent = '';
    }
  } else if (event.type === 'partial') el('partial').textContent = event.text;
  else if (event.type === 'transcript') {
    if (event.role === 'caller') el('partial').textContent = '';
    line(event.role === 'caller' ? 'You' : 'Assistant', event.text);
  } else if (event.type === 'lookup') line('Availability', event.options.length + ' options returned');
  else if (event.type === 'receipt') line('Appointment', event.status + ' · ' + event.appointment_id);
  else if (event.type === 'notice') line('Call', event.text);
}
el('start').addEventListener('click', () => {
  if (active) return;
  el('transcript').replaceChildren();
  active = new VoiceSession(receive, false);
  void active.start();
});
el('end').addEventListener('click', () => active?.end());
