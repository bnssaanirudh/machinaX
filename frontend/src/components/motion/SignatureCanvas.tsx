import { ReactNode, useEffect, useRef, useState } from 'react';

const VORTEX_TEXT = 'MACHINASENSE-X · READ-ONLY ADVISORY · ';

interface ConcentricVortexProps {
  /** Show circular warm-paper portal cutout in the center (closing CTA style). */
  irisPortal?: boolean;
  /** Center content rendered inside the iris cutout when irisPortal=true. */
  children?: ReactNode;
  className?: string;
}

/**
 * Rotating concentric typographic vortex (bearing/turbine geometry) inspired directly by
 * contentarchitecture.dev. Supports CLICK & HOLD to accelerate RPM.
 */
export function ConcentricVortex({ irisPortal = false, children, className = '' }: ConcentricVortexProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const holdingRef = useRef(false);
  const [holding, setHolding] = useState(false);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const prefersReduced =
      typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let raf = 0;
    let angleOffset = 0;
    let speed = 0.0014;
    let last = performance.now();
    let inView = true;

    const resize = () => {
      const parent = canvas.parentElement;
      if (!parent) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = parent.clientWidth;
      const h = parent.clientHeight;
      canvas.width = Math.max(1, Math.floor(w * dpr));
      canvas.height = Math.max(1, Math.floor(h * dpr));
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    resize();
    const ro = new ResizeObserver(resize);
    if (canvas.parentElement) ro.observe(canvas.parentElement);

    const io = new IntersectionObserver(
      (entries) => {
        inView = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.01 }
    );
    if (canvas.parentElement) io.observe(canvas.parentElement);

    const renderFrame = (dt: number) => {
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (w <= 0 || h <= 0) return;

      const targetSpeed = holdingRef.current ? 0.011 : 0.0014;
      speed += (targetSpeed - speed) * 0.08;
      if (!prefersReduced) angleOffset += speed * (dt / 16.67);

      ctx.fillStyle = '#0e0e0e';
      ctx.fillRect(0, 0, w, h);

      const cx = w * 0.5;
      const cy = h * 0.5;
      const maxR = Math.hypot(w, h) * 0.6;
      const rings = irisPortal ? 12 : 11;
      const startR = irisPortal ? Math.min(w, h) * 0.25 : 48;
      const step = (maxR - startR) / Math.max(rings - 1, 1);

      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';

      for (let rIdx = 0; rIdx < rings; rIdx += 1) {
        const r = startR + rIdx * step;
        const fontSize = Math.max(9.5, Math.min(20, 10 + rIdx * 0.95));
        ctx.font = `${rIdx % 3 === 0 ? 600 : 400} ${fontSize.toFixed(1)}px "Geist Mono", ui-monospace, monospace`;

        const circ = 2 * Math.PI * r;
        const charW = fontSize * 0.76;
        // Round to whole phrase repetitions so rings never collide mid-word!
        const reps = Math.max(1, Math.round(circ / (charW * VORTEX_TEXT.length)));
        const count = reps * VORTEX_TEXT.length;
        const dir = rIdx % 2 === 0 ? 1 : -1;
        const ringAngle = angleOffset * dir * (1 + (rings - rIdx) * 0.08);
        const alpha = 0.22 + (rIdx / rings) * 0.66;

        const isAccentRing = holdingRef.current && rIdx % 4 === 1;
        ctx.fillStyle = isAccentRing
          ? `rgba(255, 145, 0, ${Math.min(0.95, alpha + 0.15)})`
          : `rgba(241, 238, 231, ${alpha.toFixed(3)})`;

        for (let i = 0; i < count; i += 1) {
          const ch = VORTEX_TEXT[i % VORTEX_TEXT.length];
          if (ch === ' ') continue;
          const a = ringAngle + (i / count) * Math.PI * 2;
          const x = cx + Math.cos(a) * r;
          const y = cy + Math.sin(a) * r;
          if (x < -30 || x > w + 30 || y < -30 || y > h + 30) continue;
          ctx.save();
          ctx.translate(x, y);
          ctx.rotate(a + Math.PI / 2);
          ctx.fillText(ch, 0, 0);
          ctx.restore();
        }
      }

      if (!irisPortal) {
        ctx.strokeStyle = holdingRef.current ? '#ff9100' : 'rgba(241,238,231,0.32)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(cx, cy, holdingRef.current ? 30 : 22, 0, Math.PI * 2);
        ctx.stroke();
      }
    };

    const draw = (now: number) => {
      const dt = Math.min(48, now - last);
      last = now;
      if (inView) renderFrame(dt);
      if (!prefersReduced) {
        raf = window.requestAnimationFrame(draw);
      }
    };

    renderFrame(0);
    if (!prefersReduced) raf = window.requestAnimationFrame(draw);
    return () => {
      window.cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
    };
  }, [irisPortal]);

  const setHold = (val: boolean) => {
    holdingRef.current = val;
    setHolding(val);
  };

  return (
    <div
      className={`vortex-host ${irisPortal ? 'is-iris' : ''} ${className}`}
      onPointerDown={() => setHold(true)}
      onPointerUp={() => setHold(false)}
      onPointerLeave={() => setHold(false)}
    >
      <canvas ref={canvasRef} className="vortex-canvas" aria-hidden="true" />
      {irisPortal ? (
        <div className="iris-cutout">{children}</div>
      ) : (
        <span className={`vortex-badge ${holding ? 'active' : ''}`}>
          {holding ? 'RPM · OVERDRIVE' : 'CLICK & HOLD'}
        </span>
      )}
    </div>
  );
}

/**
 * Interactive rotating 3D ASCII rotor/sphere cloud for the dark editorial section.
 * Reacts smoothly to pointer tilt and pulses signal-orange when clicked.
 */
export function AsciiRotorSphere() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const pointerRef = useRef({ x: 0, y: 0 });
  const pulseRef = useRef(0);
  const [pulseCount, setPulseCount] = useState(0);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const prefersReduced =
      typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    // Generate Fibonacci sphere points + torus bearing race
    const pts: Array<{ x: number; y: number; z: number; ch: string; ring: boolean }> = [];
    const densityChars = '.:-=+*#%@MSX01';
    const nSphere = 420;
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < nSphere; i += 1) {
      const y = 1 - (i / (nSphere - 1)) * 2;
      const rad = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = golden * i;
      pts.push({
        x: Math.cos(theta) * rad,
        y,
        z: Math.sin(theta) * rad,
        ch: densityChars[i % densityChars.length],
        ring: false,
      });
    }
    // Bearing outer ring
    for (let i = 0; i < 96; i += 1) {
      const a = (i / 96) * Math.PI * 2;
      pts.push({
        x: Math.cos(a) * 1.28,
        y: Math.sin(a * 4) * 0.05,
        z: Math.sin(a) * 1.28,
        ch: i % 4 === 0 ? '█' : '·',
        ring: true,
      });
    }

    const resize = () => {
      const parent = canvas.parentElement;
      if (!parent) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = parent.clientWidth;
      const h = parent.clientHeight;
      canvas.width = Math.max(1, Math.floor(w * dpr));
      canvas.height = Math.max(1, Math.floor(h * dpr));
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    resize();
    const ro = new ResizeObserver(resize);
    if (canvas.parentElement) ro.observe(canvas.parentElement);

    let raf = 0;
    let rotY = 0;
    let last = performance.now();
    let inView = true;

    const io = new IntersectionObserver(
      (entries) => {
        inView = entries.some((e) => e.isIntersecting);
      },
      { threshold: 0.01 }
    );
    if (canvas.parentElement) io.observe(canvas.parentElement);

    const renderFrame = (dt: number) => {
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (w <= 0 || h <= 0) return;

      if (!prefersReduced) {
        rotY += (0.0042 + pulseRef.current * 0.02) * (dt / 16.67);
        pulseRef.current *= 0.94;
      }
      const rx = 0.28 + pointerRef.current.y * 0.45;
      const ry = rotY + pointerRef.current.x * 0.7;
      const cx = w * 0.5;
      const cy = h * 0.5;
      const scale = Math.min(w, h) * 0.34 * (1 + pulseRef.current * 0.14);

      ctx.clearRect(0, 0, w, h);
      ctx.font = '12px "Geist Mono", ui-monospace, monospace';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';

      const cosY = Math.cos(ry);
      const sinY = Math.sin(ry);
      const cosX = Math.cos(rx);
      const sinX = Math.sin(rx);

      for (let i = 0; i < pts.length; i += 1) {
        const p = pts[i];
        const x1 = p.x * cosY - p.z * sinY;
        const z1 = p.x * sinY + p.z * cosY;
        const y2 = p.y * cosX - z1 * sinX;
        const z2 = p.y * sinX + z1 * cosX;
        const depth = (z2 + 1.4) / 2.8;
        const px = cx + x1 * scale;
        const py = cy + y2 * scale;
        if (p.ring || (pulseRef.current > 0.25 && i % 5 === 0)) {
          ctx.fillStyle = `rgba(255, 145, 0, ${Math.min(0.95, 0.18 + depth * 0.75).toFixed(3)})`;
        } else {
          ctx.fillStyle = `rgba(241, 238, 231, ${Math.min(0.92, 0.10 + depth * 0.68).toFixed(3)})`;
        }
        ctx.fillText(p.ch, px, py);
      }
    };

    const draw = (now: number) => {
      const dt = Math.min(48, now - last);
      last = now;
      if (inView) renderFrame(dt);
      if (!prefersReduced) raf = window.requestAnimationFrame(draw);
    };

    renderFrame(0);
    if (!prefersReduced) raf = window.requestAnimationFrame(draw);
    return () => {
      window.cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
    };
  }, []);

  return (
    <div
      className="rotor-stage"
      onPointerMove={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        pointerRef.current = {
          x: (e.clientX - rect.left) / rect.width - 0.5,
          y: (e.clientY - rect.top) / rect.height - 0.5,
        };
      }}
      onClick={() => {
        pulseRef.current = 1.0;
        setPulseCount((c) => c + 1);
      }}
      role="button"
      tabIndex={0}
      aria-label="Interactive ASCII rotor sphere — click to pulse"
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          pulseRef.current = 1.0;
          setPulseCount((c) => c + 1);
        }
      }}
    >
      <canvas ref={canvasRef} className="rotor-canvas" />
      <span className="rotor-click-tag">
        {pulseCount > 0 ? `PULSE #${pulseCount}` : 'CLICK'}
      </span>
    </div>
  );
}

/**
 * Full-width jagged pixel/ASCII typographic dissolve seam between dark & warm-paper bands.
 */
export function AsciiDissolveSeam({ direction = 'dark-to-light' }: { direction?: 'dark-to-light' | 'light-to-dark' }) {
  const cols = 64;
  const rows = 5;
  const glyphs = '·.:-=+░▒▓█MSX01';
  const topColor = direction === 'dark-to-light' ? '#0e0e0e' : '#f1eee7';
  const botColor = direction === 'dark-to-light' ? '#f1eee7' : '#0e0e0e';
  const glyphColor = direction === 'dark-to-light' ? '#232323' : '#b8b5ad';

  const cells: ReactNode[] = [];
  for (let r = 0; r < rows; r += 1) {
    for (let c = 0; c < cols; c += 1) {
      // Deterministic pseudo-random seam height across width
      const hVal = (Math.sin(c * 0.72) * 0.35 + Math.cos(c * 1.9) * 0.25 + 0.5) * (rows - 0.5);
      const frac = Math.abs(Math.sin(c * 12.9898 + r * 78.233)) % 1;
      const isTop = r < hVal;
      const showGlyph = Math.abs(r - hVal) < 1.15 && frac > 0.32;
      cells.push(
        <span
          key={`${r}-${c}`}
          className="seam-cell"
          style={{
            background: isTop ? topColor : botColor,
            color: showGlyph ? glyphColor : 'transparent',
          }}
        >
          {showGlyph ? glyphs[Math.floor(frac * glyphs.length)] : ''}
        </span>
      );
    }
  }

  return (
    <div className="ascii-seam" aria-hidden="true">
      {cells}
    </div>
  );
}

interface AsciiShowcaseCardProps {
  id: string;
  title: string;
  subtitle: string;
  tag: string;
  metric: string;
  metricLabel: string;
  status: 'ok' | 'warn' | 'sim';
  pattern: string;
  onClick: () => void;
}

/**
 * Monochrome ASCII halftone card at rest -> crisply reveals live warm-paper readout on hover,
 * matching the showcase cards seen in the contentarchitecture.dev recording.
 */
export function AsciiShowcaseCard({
  title,
  subtitle,
  tag,
  metric,
  metricLabel,
  status,
  pattern,
  onClick,
}: AsciiShowcaseCardProps) {
  return (
    <button type="button" className="ascii-show-card" onClick={onClick}>
      <div className="ascii-show-surface">
        {/* Resting ASCII dither layer */}
        <pre className="ascii-show-art" aria-hidden="true">{pattern}</pre>

        {/* Hover reveal real readout layer */}
        <div className="ascii-show-reveal">
          <div className="ascii-reveal-top">
            <span className={`pill ${status}`}>{tag}</span>
            <span className="mono" style={{ fontSize: 10, color: '#5b5a56' }}>INSPECT →</span>
          </div>
          <div className="ascii-reveal-metric">{metric}</div>
          <div className="ascii-reveal-sub">{metricLabel}</div>
        </div>
      </div>

      <div className="ascii-show-meta">
        <span>{title}</span>
        <span className="ascii-show-tag">{subtitle}</span>
      </div>
    </button>
  );
}
