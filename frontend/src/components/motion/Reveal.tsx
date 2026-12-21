import { ReactNode, useEffect, useRef, useState } from 'react';

interface RevealProps {
  children: ReactNode;
  delayMs?: number;
  variant?: 'up' | 'wipe' | 'scale';
  immediate?: boolean;
  className?: string;
}

/**
 * Crisp IntersectionObserver entrance reveal (cubic-bezier(0.22, 1, 0.36, 1)).
 * Use immediate={true} for above-the-fold hero content so it never waits on scroll.
 */
export function Reveal({ children, delayMs = 0, variant = 'up', immediate = false, className = '' }: RevealProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [visible, setVisible] = useState<boolean>(immediate);

  useEffect(() => {
    const prefersReduced =
      typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prefersReduced || immediate) {
      setVisible(true);
      return;
    }
    const el = ref.current;
    if (!el) return;
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisible(true);
          obs.disconnect();
        }
      },
      { threshold: 0.08, rootMargin: '0px 0px -24px 0px' }
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, [immediate]);

  return (
    <div ref={ref} className={className}>
      <div
        className={`reveal reveal-${variant} ${visible ? 'in-view' : ''}`}
        style={{ transitionDelay: `${delayMs}ms`, height: '100%' }}
      >
        {children}
      </div>
    </div>
  );
}

/**
 * Gently scrolling live oscilloscope ASCII signal matrix for the hero terminal.
 * Shows continuous pressure cycles + an occasional masked packet-drop region.
 */
export function LiveAsciiWave() {
  const [tick, setTick] = useState<number>(0);

  useEffect(() => {
    const prefersReduced =
      typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prefersReduced) return;
    const id = window.setInterval(() => {
      setTick((t) => (t + 1) % 10000);
    }, 150);
    return () => window.clearInterval(id);
  }, []);

  const width = 46;
  const rows = [164, 158, 152];
  const dropStart = (36 - (tick % 46) + 46) % 46;
  const isDropped = (c: number) => c === dropStart || c === (dropStart + 1) % width;

  const waveLines = rows.map((val, rIdx) => {
    let bar = '';
    for (let c = 0; c < width; c += 1) {
      if (isDropped(c)) {
        bar += '░';
        continue;
      }
      const sig = 156.5 + Math.sin((c + tick * 0.65) * 0.36) * 5.2 + Math.cos((c + tick * 0.25) * 0.14) * 2.2;
      if (sig >= val - 1.5) bar += '█';
      else if (sig >= val - 4.0) bar += '▄';
      else bar += ' ';
    }
    const label = rIdx === 0 ? 'PS1 [bar]  164 ┼ ' : rIdx === 1 ? '           158 ┼ ' : '           152 ┼ ';
    return label + bar;
  });

  let qual = 'QUAL [0-1] 1.0 ┼ ';
  let axis = '           0.0 ┼ ';
  for (let c = 0; c < width; c += 1) {
    qual += isDropped(c) ? '░' : '▓';
    axis += c === dropStart ? '^' : '─';
  }

  return (
    <pre className="ascii-wave" aria-label="Live simulated telemetry ASCII waveform">
      {waveLines.join('\n') + '\n' + qual + '\n' + axis + '\n' + '                 ^ live packet-drop mask (simulated)'}
    </pre>
  );
}
