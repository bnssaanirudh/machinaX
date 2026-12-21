import { useEffect, useRef } from 'react';

interface AsciiCurtainProps {
  phase: 'idle' | 'cover' | 'reveal';
  label?: string;
}

const CHARS = '░▒▓█#+=:·01MSX';

/**
 * Full-screen ASCII matrix wipe curtain inspired by contentarchitecture.dev [data-ascii-curtain].
 * Uses 60fps canvas rendering with crisp signal-orange scan edge & zero layout thrash.
 */
export function AsciiCurtain({ phase, label = 'SWITCHING SURFACE' }: AsciiCurtainProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    if (phase === 'idle') return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = window.innerWidth;
    const h = window.innerHeight;
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
    ctx.scale(dpr, dpr);

    const cellW = 14;
    const cellH = 18;
    const cols = Math.ceil(w / cellW);
    const rows = Math.ceil(h / cellH);
    const start = performance.now();
    const duration = 260;
    let raf = 0;

    const draw = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      // ease-out cubic
      const eased = 1 - Math.pow(1 - t, 3);
      ctx.clearRect(0, 0, w, h);

      ctx.font = '12px "Geist Mono", ui-monospace, monospace';
      ctx.textBaseline = 'top';

      for (let r = 0; r < rows; r += 1) {
        const rn = r / Math.max(rows - 1, 1);
        const rowDelay = rn * 0.35;
        const p = phase === 'cover' ? (eased - rowDelay) / 0.65 : 1 - (eased - rowDelay) / 0.65;
        if (p <= 0) continue;

        if (p >= 0.85) {
          ctx.fillStyle = '#000000';
          ctx.fillRect(0, r * cellH, w, cellH + 1);
        } else {
          ctx.fillStyle = `rgba(0,0,0,${Math.min(0.95, p * 1.1)})`;
          ctx.fillRect(0, r * cellH, w, cellH + 1);
          for (let c = 0; c < cols; c += 1) {
            const hash = Math.sin(r * 12.9898 + c * 78.233 + now * 0.04) * 43758.5453;
            const frac = hash - Math.floor(hash);
            if (frac < 0.72) {
              const glyph = CHARS[Math.floor(frac * CHARS.length) % CHARS.length];
              ctx.fillStyle = frac > 0.62 ? '#ff9100' : 'rgba(241, 238, 231, 0.55)';
              ctx.fillText(glyph, c * cellW, r * cellH + 2);
            }
          }
        }
      }

      if (phase === 'cover' && eased > 0.4) {
        ctx.fillStyle = '#ff9100';
        ctx.font = '600 12px "Geist Mono", ui-monospace, monospace';
        const tw = ctx.measureText(`[ ${label} ]`).width;
        ctx.fillText(`[ ${label} ]`, (w - tw) / 2, h / 2 - 6);
      }

      if (t < 1) {
        raf = window.requestAnimationFrame(draw);
      }
    };

    raf = window.requestAnimationFrame(draw);
    return () => window.cancelAnimationFrame(raf);
  }, [phase, label]);

  return (
    <div
      className="ascii-curtain"
      data-ascii-curtain={phase}
      aria-hidden="true"
    >
      <canvas ref={canvasRef} />
    </div>
  );
}
