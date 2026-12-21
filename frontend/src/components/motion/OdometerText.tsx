import { ButtonHTMLAttributes, ReactNode, useEffect, useRef, useState } from 'react';

const GLYPHS = '0123456789ABCDEF#X/+-';

interface OdometerTextProps {
  text: string;
  active?: boolean;
  className?: string;
}

/**
 * Per-letter glyph-scramble odometer inspired by contentarchitecture.dev.
 * Spins each character briefly through mono glyphs before snapping onto target text.
 */
export function OdometerText({ text, active = false, className = '' }: OdometerTextProps) {
  const [display, setDisplay] = useState<string>(text);
  const rafRef = useRef<number | null>(null);
  const prevActive = useRef<boolean>(false);

  useEffect(() => {
    const prefersReduced =
      typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prefersReduced || (!active && !prevActive.current)) {
      setDisplay(text);
      prevActive.current = active;
      return;
    }
    prevActive.current = active;
    if (!active) {
      setDisplay(text);
      return;
    }

    const start = performance.now();
    const duration = 340 + Math.min(text.length * 14, 180);

    const tick = (now: number) => {
      const elapsed = now - start;
      let out = '';
      let done = true;
      for (let i = 0; i < text.length; i += 1) {
        const ch = text[i];
        if (ch === ' ' || ch === '·' || ch === '—' || ch === '/') {
          out += ch;
          continue;
        }
        const charStart = i * 16;
        const charEnd = charStart + 180;
        if (elapsed >= charEnd) {
          out += ch;
        } else if (elapsed >= charStart) {
          done = false;
          const idx = Math.floor((elapsed / 28 + i * 7) % GLYPHS.length);
          out += GLYPHS[idx];
        } else {
          done = false;
          out += ch;
        }
      }
      setDisplay(out);
      if (!done && elapsed < duration) {
        rafRef.current = window.requestAnimationFrame(tick);
      } else {
        setDisplay(text);
      }
    };

    rafRef.current = window.requestAnimationFrame(tick);
    return () => {
      if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current);
    };
  }, [active, text]);

  return (
    <span className={`odo-wrap ${className}`} data-odo="true">
      <span className="sr-only">{text}</span>
      <span aria-hidden="true" className="odo-chars">
        {display.split('').map((ch, idx) => (
          <span key={idx} className="odo-glyph" data-odometer-glyph={ch}>
            {ch === ' ' ? '\u00A0' : ch}
          </span>
        ))}
      </span>
    </span>
  );
}

interface ConnectorButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  left: string;
  right?: ReactNode;
  rightText?: string;
  variant?: 'accent' | 'dark' | 'light' | 'ghost';
  size?: 'md' | 'sm';
  href?: string;
}

/**
 * Iconic two-pill bridged connector button inspired by contentarchitecture.dev.
 * Hovering illuminates the bridge waist and runs a synchronized odometer glyph scramble.
 */
export function ConnectorButton({
  left,
  right,
  rightText,
  variant = 'accent',
  size = 'md',
  className = '',
  href,
  onClick,
  type = 'button',
  ...rest
}: ConnectorButtonProps) {
  const [hovered, setHovered] = useState(false);

  const inner = (
    <>
      <span className="cb-pill cb-left" data-text="true">
        <OdometerText text={left} active={hovered} />
      </span>
      <span className="cb-bridge" data-connector="true" aria-hidden="true">
        <svg viewBox="0 0 24 44" preserveAspectRatio="none" className="cb-bridge-svg">
          <path d="M0 0 C8 14, 16 14, 24 0 L24 44 C16 30, 8 30, 0 44 Z" fill="currentColor" />
        </svg>
      </span>
      <span className="cb-pill cb-right" data-text="true">
        {rightText ? <OdometerText text={rightText} active={hovered} /> : right}
      </span>
    </>
  );

  const cls = `cb-btn cb-${variant} cb-${size} ${className}`;
  if (href) {
    return (
      <a
        href={href}
        className={cls}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        onFocus={() => setHovered(true)}
        onBlur={() => setHovered(false)}
      >
        {inner}
      </a>
    );
  }
  return (
    <button
      type={type}
      className={cls}
      onClick={onClick}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      onFocus={() => setHovered(true)}
      onBlur={() => setHovered(false)}
      {...rest}
    >
      {inner}
    </button>
  );
}
