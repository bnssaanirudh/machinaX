import { useEffect, useState } from 'react';

interface RegionItem {
  id: string;
  code: string;
  label: string;
}

const REGIONS: RegionItem[] = [
  { id: 'hero', code: '00', label: 'Overview' },
  { id: 'architecture', code: '01', label: 'Architecture' },
  { id: 'repo', code: '02', label: 'The Repo' },
  { id: 'playground', code: '03', label: 'Safety Gate' },
  { id: 'benchmarks', code: '04', label: 'Benchmarks' },
  { id: 'surfaces', code: '05', label: 'Surfaces' },
  { id: 'faq', code: '06', label: 'FAQ' },
];

/**
 * Floating right-edge architectural minimap rail inspired by contentarchitecture.dev
 * [data-minimap-region] + @keyframes minimapScan sweep.
 */
export function TelemetryMinimap() {
  const [activeId, setActiveId] = useState<string>('hero');
  const [progress, setProgress] = useState<number>(0);
  const [scanKey, setScanKey] = useState<number>(0);

  useEffect(() => {
    const onScroll = () => {
      const docH = Math.max(document.documentElement.scrollHeight - window.innerHeight, 1);
      setProgress(Math.min(1, Math.max(0, window.scrollY / docH)));

      let current = 'hero';
      for (const r of REGIONS) {
        const el = document.getElementById(r.id);
        if (!el) continue;
        const rect = el.getBoundingClientRect();
        if (rect.top <= window.innerHeight * 0.38) current = r.id;
      }
      setActiveId((prev) => {
        if (prev !== current) setScanKey((k) => k + 1);
        return current;
      });
    };

    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  const jumpTo = (id: string) => {
    setScanKey((k) => k + 1);
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  return (
    <aside className="minimap-rail" aria-label="Page section minimap">
      <div className="minimap-track">
        <div className="minimap-fill" style={{ height: `${Math.round(progress * 100)}%` }} />
        <div key={scanKey} className="minimap-scan-beam" aria-hidden="true" />
      </div>
      <div className="minimap-pins">
        {REGIONS.map((r) => {
          const lit = activeId === r.id;
          return (
            <button
              key={r.id}
              type="button"
              data-minimap-pin={r.id}
              data-lit={lit ? 'true' : 'false'}
              className={`minimap-pin ${lit ? 'lit' : ''}`}
              onClick={() => jumpTo(r.id)}
              title={r.label}
              aria-label={`Jump to ${r.label}`}
            >
              <span className="minimap-code">{r.code}</span>
              <span className="minimap-lbl">{r.label}</span>
            </button>
          );
        })}
      </div>
    </aside>
  );
}
