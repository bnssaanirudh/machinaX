import { useEffect, useRef, useState } from 'react';
import { FAULT_SCENARIOS, HYDRAULIC_CHANNELS } from '../../api/client';
import { Reveal } from './Reveal';

interface CountUpProps {
  value: string;
}

/**
 * Smooth numeric count-up for KPI strings like "134/150", "56/56", "900.4s", "0".
 * Respects prefers-reduced-motion.
 */
export function CountUp({ value }: CountUpProps) {
  const ref = useRef<HTMLSpanElement | null>(null);
  const [text, setText] = useState<string>(value);
  const ranRef = useRef(false);

  useEffect(() => {
    const prefersReduced =
      typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prefersReduced || ranRef.current) {
      setText(value);
      return;
    }

    const match = /^(\d+(?:\.\d+)?)(.*)$/.exec(value);
    if (!match) {
      setText(value);
      return;
    }
    const target = parseFloat(match[1]);
    const suffix = match[2];
    const decimals = match[1].includes('.') ? match[1].split('.')[1].length : 0;

    const el = ref.current;
    if (!el) return;

    const obs = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting) || ranRef.current) return;
        ranRef.current = true;
        obs.disconnect();
        let start: number | null = null;
        const dur = 520;
        const tick = (now: number) => {
          if (start === null) start = now;
          const t = Math.max(0, Math.min(1, (now - start) / dur));
          const eased = 1 - Math.pow(1 - t, 3);
          const cur = Math.max(0, target * eased).toFixed(decimals);
          setText(`${cur}${suffix}`);
          if (t < 1) window.requestAnimationFrame(tick);
          else setText(value);
        };
        window.requestAnimationFrame(tick);
      },
      { threshold: 0.3 }
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, [value]);

  return <span ref={ref}>{text}</span>;
}

/**
 * Interactive 17-channel UCI 447 Selective Abstention Playground.
 * Demonstrates real quality masks, calibrated confidence gating & mandatory UNKNOWN output.
 */
export function SafetyGatePlayground() {
  const [scenarioId, setScenarioId] = useState<string>('normal');
  const scenario = FAULT_SCENARIOS.find((s) => s.id === scenarioId) ?? FAULT_SCENARIOS[0];
  const confPct = Math.round(scenario.confidence * 100);
  const thresholdPct = 60;

  return (
    <section id="playground" className="lp-section">
      <div className="lp-container">
        <Reveal variant="up">
          <div className="eyebrow">
            <span className="dot" aria-hidden="true" />
            <span>Interactive Safety Gate · Simulated Injection</span>
          </div>
        </Reveal>
        <Reveal variant="wipe" delayMs={60}>
          <h2 className="lp-h2">
            Break the sensors. Watch it abstain.
          </h2>
        </Reveal>
        <Reveal variant="up" delayMs={100}>
          <p className="lp-sub">
            Toggle fault modes below to inspect the 17-channel quality mask, calibrated confidence threshold (<code>0.60</code>), and resulting sealed advisory output. Artificial faults are labeled honestly.
          </p>
        </Reveal>

        <div className="tab-strip" role="tablist" aria-label="Sensor fault scenarios">
          {FAULT_SCENARIOS.map((s) => (
            <button
              key={s.id}
              type="button"
              role="tab"
              aria-selected={s.id === scenarioId}
              className={`tab-chip ${s.id === scenarioId ? 'active' : ''}`}
              onClick={() => setScenarioId(s.id)}
            >
              {s.label}
            </button>
          ))}
        </div>

        <div className="pg-shell">
          <div className="pg-left">
            <div className="pg-head">
              <span className="mono" style={{ fontSize: 11, color: '#8f8c84' }}>
                17-CHANNEL QUALITY MASK (UCI 447 SCHEMA)
              </span>
              <span className={`pill ${scenario.abstain ? 'bad' : 'ok'}`}>
                {scenario.badge}
              </span>
            </div>

            <div className="channel-grid">
              {HYDRAULIC_CHANNELS.map((ch) => {
                const isMasked = scenario.masked.includes(ch);
                const isFlagged = scenario.flagged.includes(ch);
                const cls = isMasked ? 'masked' : isFlagged ? 'flagged' : 'valid';
                return (
                  <div key={ch} className={`ch-cell ${cls}`}>
                    <span className="ch-name">{ch}</span>
                    <span className="ch-state">
                      {isMasked ? 'MASKED' : isFlagged ? 'FLAG' : 'OK'}
                    </span>
                  </div>
                );
              })}
            </div>

            <div className="conf-meter">
              <div className="conf-meta">
                <span>CALIBRATED JOINT MIN CONFIDENCE</span>
                <strong style={{ color: scenario.abstain ? '#e06c75' : '#98c379' }}>
                  {scenario.confidence.toFixed(4)} / gate 0.6000
                </strong>
              </div>
              <div className="conf-track">
                <div
                  className="conf-fill"
                  style={{
                    width: `${confPct}%`,
                    background: scenario.abstain ? '#e06c75' : '#98c379',
                  }}
                />
                <div className="conf-gate" style={{ left: `${thresholdPct}%` }}>
                  <span>0.60</span>
                </div>
              </div>
            </div>

            <p className="pg-desc">{scenario.desc}</p>
          </div>

          <div className="pg-right">
            <div className="terminal-head">
              <span className="terminal-dots" aria-hidden="true"><i /><i /><i /></span>
              <span>advisory_decision.json</span>
              <span style={{ color: scenario.abstain ? '#ff9100' : '#98c379' }}>
                {scenario.verdict}
              </span>
            </div>
            <pre key={scenario.id} className="terminal-body code-fade" style={{ flex: 1 }}>
              {'{\n'}
              {'  '}<span className="tk-k">"scenario"</span>: <span className="tk-s">"{scenario.id}"</span>,{`\n`}
              {'  '}<span className="tk-k">"verdict"</span>: <span className={scenario.abstain ? 'tk-b' : 'tk-s'}>"{scenario.verdict}"</span>,{`\n`}
              {'  '}<span className="tk-k">"prediction"</span>: <span className="tk-s">"{scenario.prediction}"</span>,{`\n`}
              {'  '}<span className="tk-k">"abstain"</span>: <span className="tk-b">{String(scenario.abstain)}</span>,{`\n`}
              {'  '}<span className="tk-k">"reason_code"</span>: <span className="tk-s">"{scenario.reasonCode}"</span>,{`\n`}
              {'  '}<span className="tk-k">"mean_valid_fraction"</span>: <span className="tk-n">{scenario.validFraction.toFixed(3)}</span>,{`\n`}
              {'  '}<span className="tk-k">"joint_min_confidence"</span>: <span className="tk-n">{scenario.confidence.toFixed(4)}</span>,{`\n`}
              {'  '}<span className="tk-k">"actuation_enabled"</span>: <span className="tk-b">false</span>,{`\n`}
              {'  '}<span className="tk-k">"not_early_warning"</span>: <span className="tk-b">true</span>{`\n`}
              {'}'}<span className="blink-cursor" aria-hidden="true" />
            </pre>
            <div className="pg-foot">
              Illustrative interactive sandbox mirroring <code>SelectivePolicy</code> &amp; <code>QualityMonitor</code> rules.
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
