import { useEffect, useRef } from 'react';

// Draw a static field once per resize. During a call the separate, small meter follows the actual audio.
export function SignalField() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current!;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    function paint() {
      if (!ctx) return;
      const box = canvas.getBoundingClientRect(),
        w = box.width,
        h = box.height;
      if (!w || !h) return;
      const scale = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(w * scale);
      canvas.height = Math.round(h * scale);
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const line = ctx.createLinearGradient(0, h * 0.85, w, h * 0.16);
      line.addColorStop(0, 'rgba(91,172,164,0)');
      line.addColorStop(0.22, 'rgba(112,205,183,.45)');
      line.addColorStop(0.48, 'rgba(170,234,201,.88)');
      line.addColorStop(0.78, 'rgba(139,221,210,.85)');
      line.addColorStop(1, 'rgba(86,175,186,.62)');
      ctx.strokeStyle = line;
      ctx.lineWidth = 0.9;
      for (let row = 0; row < 81; row++) {
        const v = row / 80;
        ctx.beginPath();
        for (let x = 0; x <= w + 2; x += 2) {
          const u = x / w;
          const envelope = Math.min(1, u * 3);
          const y =
            h *
            (0.56 +
              0.27 * (v - 0.5) +
              envelope *
                (0.23 * Math.sin(8 * u + 4.9 * v - 0.7) +
                  0.1 * Math.sin(13 * u - 3.8 * v + 1.7) +
                  0.085 * Math.cos(4 * u + v * 5)) -
              0.045 * u);
          if (x === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      }
    }
    const resize = new ResizeObserver(paint);
    resize.observe(canvas);
    paint();
    return () => resize.disconnect();
  }, []);
  return <canvas ref={ref} className="signal-field" aria-hidden="true" />;
}

export function WaveMeter({ analyser, running }: { analyser: AnalyserNode | null; running: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current!,
      ctx = canvas.getContext('2d');
    if (!ctx) return;
    let animation = 0,
      last = 0;
    const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const samples = new Uint8Array(analyser?.frequencyBinCount || 256);
    function frame(time: number) {
      if (!ctx) return;
      if (time - last >= (reduced ? 220 : 34) || !last) {
        last = time;
        if (running && analyser) analyser.getByteTimeDomainData(samples);
        const w = canvas.width,
          h = canvas.height;
        ctx.clearRect(0, 0, w, h);
        ctx.lineWidth = 3.5;
        ctx.lineCap = 'round';
        ctx.strokeStyle = '#adf0ce';
        for (let k = 0; k < 57; k++) {
          let power = 0;
          if (running && analyser) {
            const start = Math.floor((k * samples.length) / 57),
              stop = Math.floor(((k + 1) * samples.length) / 57);
            for (let i = start; i < stop; i++) power = Math.max(power, Math.abs(samples[i] - 128) / 128);
          }
          const amplitude = 1 + Math.min(1, power * 2.7) * (h / 2 - 3);
          const x = ((k + 0.5) * w) / 57;
          ctx.beginPath();
          ctx.moveTo(x, h / 2 - amplitude);
          ctx.lineTo(x, h / 2 + amplitude);
          ctx.stroke();
        }
      }
      if (running) animation = requestAnimationFrame(frame);
    }
    frame(performance.now());
    return () => cancelAnimationFrame(animation);
  }, [analyser, running]);
  return <canvas className="wave-meter" ref={ref} width="342" height="48" aria-hidden="true" />;
}
