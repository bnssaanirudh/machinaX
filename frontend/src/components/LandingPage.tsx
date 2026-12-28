import { useEffect, useState } from 'react';
import {
  ArrowRight, Check, ChevronDown, Copy, FileCode2, Menu, Terminal, X,
} from 'lucide-react';
import {
  Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import {
  OFFLINE_CMAPSS,
  OFFLINE_CWRU_DG,
  OFFLINE_PADERBORN_9B,
  OFFLINE_PHM2012_FULL,
  OFFLINE_VERIFIED_MODELS,
  QUALIFICATION_FACTS,
  REPO_SNIPPETS,
} from '../api/client';
import { ConnectorButton, OdometerText } from './motion/OdometerText';
import { Reveal } from './motion/Reveal';
import { CountUp, SafetyGatePlayground } from './motion/SafetyGatePlayground';
import {
  AsciiDissolveSeam,
  AsciiRotorSphere,
  AsciiShowcaseCard,
  ConcentricVortex,
} from './motion/SignatureCanvas';

type BenchTab = 'uci447' | 'phm2012' | 'paderborn' | 'cmapss' | 'cwru';

const MARQUEE_TEXT =
  'v1.0.0-rc4 · 211/228 VERIFIED · ZERO ACTUATION · 3 ZERO-PICKLE BUNDLES · 5h 12m SYNTHETIC CHECKPOINT (313/313 DIGESTS · 5 RESTARTS) · TRIPLE-GREEN CI · ';

const FAQS = [
  {
    q: 'Is hydraulic cycle-end diagnosis considered early warning?',
    a: 'No. Hydraulic diagnosis runs at the end of a measured 60-second cycle and reports contemporaneous component state. Genuine prospective early warning is evaluated strictly on longitudinal run-to-failure trajectories (NASA C-MAPSS FD001–FD004 and full IEEE PHM 2012 / PRONOSTIA).',
  },
  {
    q: 'Can MachinaSense-X send commands or control physical equipment?',
    a: 'Never. actuation_enabled=false is enforced across the REST API, MQTT subscriber ACL (read-only), OPC-UA adapter (write_value / call_method raise PermissionError), SQLite/PostgreSQL CHECK constraints, and human-reviewed CMMS exports.',
  },
  {
    q: 'Why are negative findings and weaker neural scores kept visible?',
    a: 'Because honest industrial research never hides inconvenient baselines. On clean UCI Hydraulic 447, classical Logistic Regression (0.8737) beats neural fusion (0.8258). On full Paderborn 31/31 untouched real bearings, LR (0.6243) still scores 0–2.5% on 3 of 8 unseen bearings, and compound KB23/24/27 faults hit 0% UNKNOWN abstention. Classical models are retained whenever they outperform deep models.',
  },
  {
    q: 'What is verified right now versus still PARTIAL or BLOCKED?',
    a: 'On canonical C01–C228: 211 DONE, 16 PARTIAL, 1 BLOCKED (C87). Real TimescaleDB 2.17.2 (migrations 001–010, monotonic lease fencing tokens, demo sessions, pg_dump/pg_restore), Mosquitto 2.0.20 (auth, ACL), hardened slim Dockerfile.api 5-service prod Compose (zero pillow), and Playwright E2E all pass in GitHub Actions. A 5h 12m partial synthetic endurance checkpoint verified 313 cycles, 42,568 readings, 313/313 digests, and 5 restarts. Live production Kubernetes, physical ARM64/Jetson/IPC hardware, plant PLC, full 24h soak, XJTU-SY, and authorized cloud staging remain open.',
  },
  {
    q: 'How do I verify everything locally on a clean host?',
    a: 'Run python scripts/run_local_ci.py for offline parity (Ruff, mypy on 101 files, 228-ticket register validator, zero-pickle SHA-256 bundle check, offline pytest suite, evidence verifier). Use npm ci && npm run build inside frontend/ to rebuild the React/TypeScript/Vite app.',
  },
];

const SHOWCASE_CARDS: Array<{
  id: BenchTab;
  title: string;
  subtitle: string;
  tag: string;
  metric: string;
  metricLabel: string;
  status: 'ok' | 'warn' | 'sim';
  pattern: string;
}> = [
  {
    id: 'uci447',
    title: 'UCI HYDRAULIC 447',
    subtitle: '2,205 CYCLES · 17 CH',
    tag: 'real_lab_rig',
    metric: '0.8737',
    metricLabel: 'Top clean macro-F1 (Logistic Regression vs 0.8258 neural fusion)',
    status: 'ok',
    pattern: `░░░░░░░░░░▒▒▓▓████▓▓▒▒░░░░░░░░░░
░░░░░░▒▒▓▓██▀▀    ▀▀██▓▓▒▒░░░░░░
░░░░▒▒██▀▀  ▄▄████▄▄  ▀▀██▒▒░░░░
░░▒▒██▀   ▄██▀▀▀▀▀▀██▄   ▀██▒▒░░
░░▓▓██    ██  PS1   ██    ██▓▓░░
░░▒▒██▄   ▀██▄▄▄▄▄▄██▀   ▄██▒▒░░
░░░░▒▒██▄▄  ▀▀████▀▀  ▄▄██▒▒░░░░
░░░░░░▒▒▓▓██▄▄    ▄▄██▓▓▒▒░░░░░░
░░░░░░░░░░▒▒▓▓████▓▓▒▒░░░░░░░░░░`,
  },
  {
    id: 'phm2012',
    title: 'IEEE PHM 2012 FULL',
    subtitle: '6 → 11 BEARINGS · C113 DONE',
    tag: 'real_lab_rig',
    metric: '0.1966',
    metricLabel: 'PHM2012 RF score (vs 0.0214 naive) · 90.91% early warning',
    status: 'ok',
    pattern: `════════════════════════════════
  ▄▄    ▄▄       ▄▄▄       ▄███
 ████  ████     █████     ▄█████
████████████  ▄███████▄  ███████
████████████████████████████████
·············  run-to-failure  ·
▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▒▒▒▒▒▒▒▒░░░░░
────────────────────────────────`,
  },
  {
    id: 'paderborn',
    title: 'PADERBORN 31/31',
    subtitle: '2,480 .MAT · C111 DONE',
    tag: 'real_lab_rig',
    metric: '0.6243',
    metricLabel: 'Untouched 8 real bearings LR (CI 0.25–0.89) · KB 0% UNKNOWN',
    status: 'ok',
    pattern: `┼───┼───┼───┼───┼───┼───┼───┼───
│▓▓▓│░░░│███│▒▒▒│▓▓▓│░░░│███│▒▒▒
│▓▓▓│▒▒▒│███│▓▓▓│▒▒▒│░░░│▓▓▓│███
│░░░│███│▓▓▓│▒▒▒│███│▓▓▓│▒▒▒│░░░
┼───┼───┼───┼───┼───┼───┼───┼───
  VIB + CUR1 + CUR2  (64 kHz)
┼───┼───┼───┼───┼───┼───┼───┼───
│▒▒▒│▓▓▓│░░░│███│▓▓▓│▒▒▒│███│▓▓▓
┼───┼───┼───┼───┼───┼───┼───┼───`,
  },
  {
    id: 'cmapss',
    title: 'NASA C-MAPSS',
    subtitle: 'FD001–FD004 · 13/13 SHA-256',
    tag: 'simulated',
    metric: '19.86',
    metricLabel: 'FD001 HGBR RMSE · conformal width cut 49%–80%',
    status: 'sim',
    pattern: `▀████████████████████▄▄▄░░░░░░░░
  ▀▀█████████████████████▄▄░░░░░
     ▀▀█████████████████████▄░░░
        ▀▀████████████████████▄░
           ▀▀███████████████████
              ▀▀████████████████
 ◄──── causal horizon: 30c ────►
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░`,
  },
];

function NavPillLink({ href, label }: { href: string; label: string }) {
  const [hov, setHov] = useState(false);
  return (
    <a
      href={href}
      className="fp-nav-link"
      onMouseEnter={() => setHov(true)}
      onMouseLeave={() => setHov(false)}
    >
      <OdometerText text={label} active={hov} />
    </a>
  );
}

interface LandingPageProps {
  onOpenConsole: (initialTab?: string) => void;
}

export default function LandingPage({ onOpenConsole }: LandingPageProps) {
  const [copied, setCopied] = useState(false);
  const [repoCopied, setRepoCopied] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [selectedSnippet, setSelectedSnippet] = useState(0);
  const [benchTab, setBenchTab] = useState<BenchTab>('uci447');
  const [openFaq, setOpenFaq] = useState<number>(0);
  const [scrollPct, setScrollPct] = useState<number>(0);

  useEffect(() => {
    let ticking = false;
    const onScroll = () => {
      if (!ticking) {
        window.requestAnimationFrame(() => {
          const docH = Math.max(document.documentElement.scrollHeight - window.innerHeight, 1);
          setScrollPct(Math.min(1, Math.max(0, window.scrollY / docH)));
          ticking = false;
        });
        ticking = true;
      }
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  useEffect(() => {
    if (!mobileMenuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMobileMenuOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mobileMenuOpen]);

  const [cliOs, setCliOs] = useState<'unix' | 'win'>('unix');
  const cliCmd = cliOs === 'unix' ? 'bash scripts/demo_start.sh' : '.\\scripts\\demo_start.ps1';
  const snippet = REPO_SNIPPETS[selectedSnippet];

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(cliCmd);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  const handleRepoCopy = async () => {
    try {
      await navigator.clipboard.writeText(snippet.code);
      setRepoCopied(true);
      window.setTimeout(() => setRepoCopied(false), 1800);
    } catch {
      setRepoCopied(false);
    }
  };

  const jumpToBench = (t: BenchTab) => {
    setBenchTab(t);
    document.getElementById('benchmarks')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  return (
    <div className="lp-wrap">
      {/* Floating Centered Dark Glass Pill Navbar + Live Ticker (matches video!) */}
      <header className="fp-nav-shell">
        <div className="fp-nav-pill">
          <button type="button" className="fp-mark-btn" onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })} aria-label="MachinaSense-X Home">
            <span className="lp-mark" style={{ width: 24, height: 24, fontSize: 9 }}>MSX</span>
          </button>

          <nav className="fp-nav-links" aria-label="Landing navigation">
            <NavPillLink href="#architecture" label="Features" />
            <NavPillLink href="#showcase" label="Corpora" />
            <NavPillLink href="#repo" label="The Repo" />
            <NavPillLink href="#playground" label="Safety Gate" />
            <NavPillLink href="#faq" label="FAQ" />
          </nav>

          <button
            type="button"
            className="fp-console-chip"
            onClick={() => onOpenConsole('fleet')}
          >
            Console ↗
          </button>

          <button
            type="button"
            className="mobile-menu-btn dark-mob"
            aria-label={mobileMenuOpen ? 'Close navigation menu' : 'Open navigation menu'}
            aria-expanded={mobileMenuOpen}
            onClick={() => setMobileMenuOpen((v) => !v)}
          >
            {mobileMenuOpen ? <X size={15} aria-hidden="true" /> : <Menu size={15} aria-hidden="true" />}
          </button>
        </div>

        <div className="fp-marquee-wrap" aria-hidden="true">
          <div className="fp-marquee-track">
            <span>{MARQUEE_TEXT}</span>
            <span>{MARQUEE_TEXT}</span>
          </div>
          <div className="scroll-progress-bar" style={{ transform: `scaleX(${scrollPct})` }} />
        </div>

        {mobileMenuOpen && (
          <nav className="mobile-drawer fp-mob-drawer" aria-label="Mobile navigation">
            {[
              ['#architecture', '01 · Architecture'],
              ['#showcase', '02 · Corpora Showcase'],
              ['#repo', '03 · The Repo'],
              ['#playground', '04 · Safety Gate'],
              ['#benchmarks', '05 · Benchmarks'],
              ['#faq', '06 · FAQ'],
            ].map(([href, label]) => (
              <a key={href} href={href} onClick={() => setMobileMenuOpen(false)}>
                {label}
              </a>
            ))}
          </nav>
        )}
      </header>

      {/* FULL-BLEED 50/50 SPLIT HERO WITH KINETIC CONCENTRIC VORTEX */}
      <section id="hero" className="vsplit-hero">
        <div className="vsplit-left">
          <div className="vsplit-left-inner">
            <div className="eyebrow">
              <span className="dot" aria-hidden="true" />
              <span>v1.0.0-rc4 · Read-Only Advisory · Zero Actuation</span>
            </div>

            <h1 className="vsplit-h1">
              Industrial AI that<br />
              knows when to abstain.
            </h1>

            <p className="vsplit-lead">
              Zero-pickle verified ML bundles, lease-fenced FastAPI + TimescaleDB pipelines,
              calibrated <code>UNKNOWN</code> abstention, digital twin simulation, and human-reviewed advisories
              across <strong>6 industrial corpora + AI4I</strong>. No silent mock fallbacks, zero physical actuation.
            </p>

            <div className="lp-cta-row">
              <ConnectorButton
                left="Run"
                rightText="Incident Demo"
                variant="dark"
                onClick={() => onOpenConsole('command')}
              />
              <button type="button" className="ca-btn soft-btn" onClick={() => onOpenConsole('fleet')}>
                Open Console
              </button>
              <a className="ca-btn soft-btn" href="#playground">
                Try Safety Gate
              </a>
            </div>

            <div className="lp-cmd-bar" aria-label="Local demo launch command">
              <Terminal size={13} color="#5b5a56" aria-hidden="true" />
              <div role="group" aria-label="Select shell" style={{ display: 'inline-flex', gap: 2, marginRight: 4, flexShrink: 0 }}>
                <button
                  type="button"
                  onClick={() => setCliOs('unix')}
                  style={{
                    fontFamily: 'inherit', fontSize: 10, padding: '2px 6px', borderRadius: 3, cursor: 'pointer',
                    border: '1px solid rgba(24,24,24,0.18)',
                    background: cliOs === 'unix' ? '#181818' : 'transparent',
                    color: cliOs === 'unix' ? '#faf8f3' : '#5b5a56',
                  }}
                >
                  Mac/Linux
                </button>
                <button
                  type="button"
                  onClick={() => setCliOs('win')}
                  style={{
                    fontFamily: 'inherit', fontSize: 10, padding: '2px 6px', borderRadius: 3, cursor: 'pointer',
                    border: '1px solid rgba(24,24,24,0.18)',
                    background: cliOs === 'win' ? '#181818' : 'transparent',
                    color: cliOs === 'win' ? '#faf8f3' : '#5b5a56',
                  }}
                >
                  Win
                </button>
              </div>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{cliCmd}</span>
              <button type="button" className="lp-cmd-copy" onClick={handleCopy}>
                {copied ? <Check size={11} aria-hidden="true" /> : <Copy size={11} aria-hidden="true" />}{' '}
                {copied ? 'Copied' : 'Copy'}
              </button>
            </div>
          </div>

          <a href="#architecture" className="scroll-dive-cue">
            <span className="dive-ring" aria-hidden="true"><i /></span>
            <span>SCROLL TO DIVE IN</span>
          </a>
        </div>

        <div className="vsplit-right">
          <ConcentricVortex />
        </div>
      </section>

      {/* DARK EDITORIAL SCROLL + INTERACTIVE 3D ASCII ROTOR SPHERE */}
      <section id="architecture" className="dark-editorial">
        <div className="lp-container dark-ed-grid">
          <div className="dark-ed-copy">
            <Reveal variant="up">
              <div className="eyebrow on-dark">
                <span className="dot" aria-hidden="true" />
                <span>Core Architecture · Phases I–XXII</span>
              </div>
              <h2 className="lp-h2" style={{ color: '#fff', maxWidth: '16ch' }}>
                Every decision already made. So you can trust the numbers.
              </h2>
              <p className="lp-sub" style={{ maxWidth: '48ch' }}>
                The production foundation for honest industrial diagnosis: leakage controls, calibration,
                real container verification, and read-only safety built in from commit one.
              </p>
            </Reveal>

            <div className="dark-spec-list">
              {[
                { idx: '001 / LEAKAGE CONTROLS', title: 'Disjoint before features.', body: 'Guard-gapped blocked splits, engine-disjoint trajectories, and bearing-disjoint train/val/test partitions frozen with SHA-256 manifests before scaling.' },
                { idx: '002 / CALIBRATED UNKNOWN', title: 'Abstention is a first-class output.', body: 'Regularized temperature scaling, conformal intervals, and per-channel quality masks force explicit UNKNOWN verdicts when sensors flatline, drift, or vanish.' },
                { idx: '003 / LIVE SERVICES CI', title: 'Verified real containers.', body: 'Real TimescaleDB 2.17.2 (migrations, tenant isolation, pg_dump/pg_restore) and Mosquitto 2.0.20 (auth, anonymous reject, ACL publish-block) pass in GitHub Actions.' },
                { idx: '004 / READ-ONLY SAFETY', title: 'Advisory, never actuation.', body: 'Broker ACLs, SQL CHECK constraints, and Python PermissionErrors block write commands. Production mode fails closed on missing DSN or short JWT secret.' },
              ].map((s, i) => (
                <Reveal key={s.idx} variant="up" delayMs={i * 70}>
                  <article className="dark-spec-item">
                    <span className="arch-idx">{s.idx}</span>
                    <h3>{s.title}</h3>
                    <p>{s.body}</p>
                  </article>
                </Reveal>
              ))}
            </div>
          </div>

          <div className="dark-ed-sphere">
            <div className="dark-ed-sticky">
              <AsciiRotorSphere />
            </div>
          </div>
        </div>
      </section>

      {/* ASCII-TO-REAL SHOWCASE GRID (matches video 019.8s - 024.8s!) */}
      <section id="showcase" className="dark-showcase">
        <div className="lp-container">
          <Reveal variant="up">
            <div className="eyebrow on-dark">
              <span className="dot" aria-hidden="true" />
              <span>Measured Cohorts · Hover to Reveal Live Readout</span>
            </div>
            <h2 className="lp-h2" style={{ color: '#fff', maxWidth: '20ch' }}>
              Work backed by real evidence.
            </h2>
            <p className="lp-sub" style={{ maxWidth: '58ch' }}>
              Four primary corpora rendered in monochrome ASCII signal art. Hover any card to inspect its verified benchmark score; click to open its full chart and baseline table.
            </p>
          </Reveal>

          <div className="showcase-grid">
            {SHOWCASE_CARDS.map((card, i) => (
              <Reveal key={card.id} variant="scale" delayMs={i * 70}>
                <AsciiShowcaseCard
                  {...card}
                  onClick={() => jumpToBench(card.id)}
                />
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* JAGGED ASCII / PIXEL DISSOLVE HORIZON SEAM (exact video 029.7s effect!) */}
      <AsciiDissolveSeam direction="dark-to-light" />

      {/* Verified Partial Endurance Checkpoint Strip */}
      <section className="lp-strip" aria-label="Verified RC4 partial endurance checkpoint">
        <div className="lp-container">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 14 }}>
            <span className="mono" style={{ fontSize: 11, color: '#5b5a56', letterSpacing: '0.06em', textTransform: 'uppercase' }}>
              Verified RC4 Partial Synthetic Endurance Checkpoint · 24 Dec 2026
            </span>
            <span className="pill sim">synthetic TestClient · not plant data · not 24h qualified</span>
          </div>
          <div className="lp-strip-grid">
            {QUALIFICATION_FACTS.map((f, i) => (
              <Reveal key={f.label} variant="up" delayMs={i * 60}>
                <div className="lp-strip-cell">
                  <div className="lp-strip-val"><CountUp value={f.value} /></div>
                  <div className="lp-strip-lbl">{f.label}</div>
                </div>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* FULL-WIDTH DARK IDE REPO EXPLORER (matches video 044.6s!) */}
      <section id="repo" className="lp-section">
        <div className="lp-container">
          <Reveal variant="up">
            <div className="eyebrow">
              <span className="dot" aria-hidden="true" />
              <span>The Repo · Real Source, SQL, ACL &amp; Manifests</span>
            </div>
            <h2 className="lp-h2">
              This is the actual repo.
            </h2>
            <p className="lp-sub">
              Inspect production code paths, TimescaleDB idempotent SQL, read-only Mosquitto ACLs, and SHA-256 qualification manifests straight from the workspace.
            </p>
          </Reveal>

          <div className="repo-shell">
            <aside className="repo-tree" aria-label="Repository files">
              <div className="repo-tree-title">machinasense-x /</div>
              {REPO_SNIPPETS.map((item, idx) => (
                <button
                  key={item.path}
                  type="button"
                  className={`repo-file-btn ${idx === selectedSnippet ? 'active' : ''}`}
                  onClick={() => setSelectedSnippet(idx)}
                >
                  <FileCode2 size={13} style={{ flexShrink: 0 }} aria-hidden="true" />
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {item.path.split('/').slice(-2).join('/')}
                  </span>
                </button>
              ))}
            </aside>

            <div className="repo-viewer">
              <div className="repo-viewer-bar">
                <span>{snippet.path}</span>
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span className="pill accent">{snippet.tag}</span>
                  <button type="button" className="repo-copy-btn" onClick={handleRepoCopy}>
                    {repoCopied ? <Check size={11} aria-hidden="true" /> : <Copy size={11} aria-hidden="true" />}{' '}
                    {repoCopied ? 'Copied' : 'Copy'}
                  </button>
                </div>
              </div>
              <pre key={snippet.path} className="repo-code code-fade">
                {snippet.code}
                <span className="blink-cursor" aria-hidden="true" />
              </pre>
              <div style={{ padding: '12px 20px', borderTop: '1px solid #262626', fontSize: 12, color: '#9e9b93', fontFamily: 'var(--font-mono)' }}>
                {snippet.summary}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Interactive 17-Channel Safety Gate Playground */}
      <SafetyGatePlayground />

      {/* 5-Corpus Independent Benchmarks */}
      <section id="benchmarks" className="lp-section white">
        <div className="lp-container">
          <div className="eyebrow">
            <span className="dot" aria-hidden="true" />
            <span>Independent Benchmarks · Never Pooled Across Datasets</span>
          </div>
          <h2 className="lp-h2">
            Measured results. Negative findings kept.
          </h2>
          <p className="lp-sub">
            Every corpus reports its own acquisition type, split strategy, and baseline comparison. No cross-dataset headline score is fabricated.
          </p>

          <div className="tab-strip" role="tablist" aria-label="Dataset benchmarks">
            <button role="tab" aria-selected={benchTab === 'uci447'} type="button" className={`tab-chip ${benchTab === 'uci447' ? 'active' : ''}`} onClick={() => setBenchTab('uci447')}>
              UCI Hydraulic 447
            </button>
            <button role="tab" aria-selected={benchTab === 'phm2012'} type="button" className={`tab-chip ${benchTab === 'phm2012' ? 'active' : ''}`} onClick={() => setBenchTab('phm2012')}>
              PHM 2012 Full (C113 DONE)
            </button>
            <button role="tab" aria-selected={benchTab === 'paderborn'} type="button" className={`tab-chip ${benchTab === 'paderborn' ? 'active' : ''}`} onClick={() => setBenchTab('paderborn')}>
              Paderborn 31/31 (C111 DONE)
            </button>
            <button role="tab" aria-selected={benchTab === 'cmapss'} type="button" className={`tab-chip ${benchTab === 'cmapss' ? 'active' : ''}`} onClick={() => setBenchTab('cmapss')}>
              NASA C-MAPSS (Simulated)
            </button>
            <button role="tab" aria-selected={benchTab === 'cwru'} type="button" className={`tab-chip ${benchTab === 'cwru' ? 'active' : ''}`} onClick={() => setBenchTab('cwru')}>
              CWRU 12 kHz (LOLO vs LODO)
            </button>
          </div>

          <div key={benchTab} className="tab-panel-enter">
            {benchTab === 'uci447' && (
              <div className="bench-grid">
                <div className="paper-card">
                  <h3><span>Macro-F1 · Cycle-End Diagnosis</span><span className="pill ok">real_lab_rig</span></h3>
                  <div style={{ height: 300 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={OFFLINE_VERIFIED_MODELS.slice(0, 8)} layout="vertical" margin={{ left: 10, right: 18 }}>
                        <CartesianGrid stroke="#dedede" strokeDasharray="3 3" horizontal={false} />
                        <XAxis type="number" domain={[0, 1]} stroke="#5b5a56" fontSize={11} />
                        <YAxis type="category" dataKey="name" width={155} stroke="#232323" fontSize={10.5} />
                        <Tooltip />
                        <Bar dataKey="macro_f1" fill="#232323" radius={[0, 2, 2, 0]} isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <p className="kpi-sub" style={{ marginBottom: 0 }}>
                    <strong>Honest finding:</strong> Classical Logistic Regression (<code>0.8737</code>) outperforms neural fusion (<code>0.8258</code>) on clean tabular features and is retained as the top clean baseline.
                  </p>
                </div>
                <div className="paper-card" style={{ overflowX: 'auto' }}>
                  <h3><span>Verified Leaderboard (3 Seeds)</span><span className="pill">split f87d7eb2…</span></h3>
                  <table>
                    <thead><tr><th>Model</th><th>Macro-F1</th><th>Exact Acc</th><th>Role</th></tr></thead>
                    <tbody>
                      {OFFLINE_VERIFIED_MODELS.slice(0, 8).map((m) => (
                        <tr key={m.name}>
                          <td className="mono">{m.name}</td>
                          <td className="mono">{m.macro_f1.toFixed(4)}</td>
                          <td className="mono">{m.exact_acc.toFixed(4)}</td>
                          <td style={{ fontSize: 12, color: 'var(--dark-grey)' }}>{m.notes}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {benchTab === 'phm2012' && (
              <div className="bench-grid">
                <div className="paper-card">
                  <h3><span>Official PHM 2012 Asymmetric Score</span><span className="pill ok">real_lab_rig · C113 DONE</span></h3>
                  <div style={{ height: 280 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={OFFLINE_PHM2012_FULL}>
                        <CartesianGrid stroke="#dedede" strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="model" stroke="#5b5a56" fontSize={10.5} />
                        <YAxis domain={[0, 0.25]} stroke="#5b5a56" fontSize={11} />
                        <Tooltip />
                        <Bar dataKey="score" fill="#ff9100" radius={[2, 2, 0, 0]} isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <p className="kpi-sub" style={{ marginBottom: 0 }}>
                    ALL 6 <code>Learning_set</code> → ALL 11 truncated <code>Test_set</code> bearings (22,689 CSVs). Early warning: <strong>10/11 (90.91%)</strong> detected, median lead <strong>45.0s</strong>, FA <strong>0.0030</strong>/early snapshot.
                  </p>
                </div>
                <div className="paper-card">
                  <h3><span>RUL Error &amp; Score Table</span><span className="pill">6 train → 11 test</span></h3>
                  <table>
                    <thead><tr><th>Model</th><th>MAE (s)</th><th>Med |Err|</th><th>Score</th></tr></thead>
                    <tbody>
                      {OFFLINE_PHM2012_FULL.map((r) => (
                        <tr key={r.model}>
                          <td className="mono">{r.model}</td>
                          <td className="mono">{r.mae_s.toFixed(1)}</td>
                          <td className="mono">{r.med_ae_s.toFixed(1)}</td>
                          <td className="mono" style={{ fontWeight: r.model === 'random_forest' ? 600 : 400 }}>{r.score.toFixed(4)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {benchTab === 'paderborn' && (
              <div className="bench-grid">
                <div className="paper-card">
                  <h3><span>Untouched Real Bearings: Single vs Multimodal</span><span className="pill ok">31/31 · C111 DONE</span></h3>
                  <div style={{ height: 280 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={OFFLINE_PADERBORN_9B}>
                        <CartesianGrid stroke="#dedede" strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="model" stroke="#5b5a56" fontSize={10} />
                        <YAxis domain={[0, 0.7]} stroke="#5b5a56" fontSize={11} />
                        <Tooltip />
                        <Legend />
                        <Bar dataKey="vib_f1" name="Vibration" fill="#cbcbcb" isAnimationActive={false} />
                        <Bar dataKey="cur_f1" name="Current" fill="#5b5a56" isAnimationActive={false} />
                        <Bar dataKey="multi_f1" name="Multimodal" fill="#ff9100" isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <p className="kpi-sub" style={{ marginBottom: 0 }}>
                    <strong>Honest caveat:</strong> LR hits 100% on 5/8 untouched real bearings but 0–2.5% on K005/KA30/KI17 (CI [0.25, 0.89]); compound KB23/24/27 hit 0% UNKNOWN abstention. All 4 Z11 waveform fusion heads trailed LR (100% all-missing UNKNOWN).
                  </p>
                </div>
                <div className="paper-card">
                  <h3><span>Bearing-Disjoint Study A (2,480 .mat)</span><span className="pill">8 untouched real test</span></h3>
                  <table>
                    <thead><tr><th>Model</th><th>Vib F1</th><th>Cur F1</th><th>Multi F1</th><th>ECE</th></tr></thead>
                    <tbody>
                      {OFFLINE_PADERBORN_9B.map((r) => (
                        <tr key={r.model}>
                          <td className="mono">{r.model}</td>
                          <td className="mono">{r.vib_f1.toFixed(4)}</td>
                          <td className="mono">{r.cur_f1.toFixed(4)}</td>
                          <td className="mono" style={{ fontWeight: 600 }}>{r.multi_f1.toFixed(4)}</td>
                          <td className="mono">{r.ece.toFixed(4)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {benchTab === 'cmapss' && (
              <div className="bench-grid">
                <div className="paper-card">
                  <h3><span>Scaled vs Unscaled Conformal Width</span><span className="pill sim">simulated · 13/13 SHA-256</span></h3>
                  <div style={{ height: 280 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={OFFLINE_CMAPSS}>
                        <CartesianGrid stroke="#dedede" strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="subset" stroke="#5b5a56" fontSize={11} />
                        <YAxis stroke="#5b5a56" fontSize={11} />
                        <Tooltip />
                        <Legend />
                        <Bar dataKey="unscaled_width" name="Unscaled Width" fill="#cbcbcb" isAnimationActive={false} />
                        <Bar dataKey="scaled_width" name="Scaled Width" fill="#232323" isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <p className="kpi-sub" style={{ marginBottom: 0 }}>
                    Official NASA <code>CMAPSSData.zip</code> verified byte-for-byte (13/13 SHA-256). Locally scaled conformal intervals cut width <strong>49%–80%</strong>. Simulated trajectories only.
                  </p>
                </div>
                <div className="paper-card">
                  <h3><span>FD001–FD004 Engine-Disjoint Metrics</span><span className="pill sim">707 test engines</span></h3>
                  <table>
                    <thead><tr><th>Subset</th><th>Engines</th><th>HGBR RMSE</th><th>Cov</th><th>Width (Scaled)</th></tr></thead>
                    <tbody>
                      {OFFLINE_CMAPSS.map((c) => (
                        <tr key={c.subset}>
                          <td className="mono">{c.subset}</td>
                          <td className="mono">{c.engines}</td>
                          <td className="mono">{c.hgbr_rmse.toFixed(2)}</td>
                          <td className="mono">{c.scaled_cov.toFixed(3)}</td>
                          <td className="mono">{c.scaled_width.toFixed(1)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {benchTab === 'cwru' && (
              <div className="bench-grid">
                <div className="paper-card">
                  <h3><span>Load Shift vs Unseen Severity (Macro-F1)</span><span className="pill ok">real_lab_rig · C118</span></h3>
                  <div style={{ height: 280 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={OFFLINE_CWRU_DG} layout="vertical" margin={{ left: 10, right: 18 }}>
                        <CartesianGrid stroke="#dedede" strokeDasharray="3 3" horizontal={false} />
                        <XAxis type="number" domain={[0, 1.05]} stroke="#5b5a56" fontSize={11} />
                        <YAxis type="category" dataKey="setting" width={125} stroke="#232323" fontSize={10.5} />
                        <Tooltip />
                        <Bar dataKey="macro_f1" fill="#ff9100" radius={[0, 2, 2, 0]} isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <p className="kpi-sub" style={{ marginBottom: 0 }}>
                    <strong>Key distinction:</strong> Leave-one-load-out (<code>0.989–1.000</code>) is NOT unseen equipment. Unseen severity <code>0.014&quot;</code> dropped raw CNN to <code>0.4390</code>, recovered to <code>0.7465</code> via spectral RF.
                  </p>
                </div>
                <div className="paper-card">
                  <h3><span>Domain Generalization Breakdown</span><span className="pill">28 .mat files</span></h3>
                  <table>
                    <thead><tr><th>Setting</th><th>Regime</th><th>Macro-F1</th><th>Note</th></tr></thead>
                    <tbody>
                      {OFFLINE_CWRU_DG.map((c) => (
                        <tr key={c.setting}>
                          <td className="mono">{c.setting}</td>
                          <td className="mono">{c.regime}</td>
                          <td className="mono" style={{ fontWeight: 600 }}>{c.macro_f1.toFixed(4)}</td>
                          <td style={{ fontSize: 12, color: 'var(--dark-grey)' }}>{c.note}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        </div>
      </section>

      {/* Smooth Grid-Row FAQ Accordion */}
      <section id="faq" className="lp-section">
        <div className="lp-container">
          <div className="eyebrow">
            <span className="dot" aria-hidden="true" />
            <span>Scope, Safety &amp; Honest Limits</span>
          </div>
          <h2 className="lp-h2">Before you deploy</h2>

          <div className="faq-list">
            {FAQS.map((item, idx) => {
              const isOpen = openFaq === idx;
              return (
                <div key={item.q} className="faq-item">
                  <button
                    type="button"
                    className="faq-q"
                    aria-expanded={isOpen}
                    onClick={() => setOpenFaq(isOpen ? -1 : idx)}
                  >
                    <span className="faq-idx">0{idx + 1}</span>
                    <span className="faq-title">{item.q}</span>
                    <ChevronDown
                      size={18}
                      style={{
                        transform: isOpen ? 'rotate(180deg)' : 'rotate(0deg)',
                        transition: 'transform 0.28s cubic-bezier(0.22, 1, 0.36, 1)',
                        color: isOpen ? '#ff9100' : '#5b5a56',
                      }}
                      aria-hidden="true"
                    />
                  </button>
                  <div className={`faq-a-grid ${isOpen ? 'open' : ''}`}>
                    <div className="faq-a-inner">
                      <div className="faq-a">{item.a}</div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </section>

      {/* CLOSING CONCENTRIC VORTEX IRIS PORTAL (exact video 034.7s effect!) */}
      <section className="iris-section" aria-label="Launch MachinaSense-X Console">
        <ConcentricVortex irisPortal>
          <div className="iris-inner">
            <h2 className="iris-h2">
              Ready to inspect<br />every signal.
            </h2>
            <ConnectorButton
              left="Open"
              right={<ArrowRight size={14} aria-hidden="true" />}
              variant="dark"
              onClick={() => onOpenConsole('fleet')}
            />
          </div>
        </ConcentricVortex>
      </section>

      {/* ULTRA-MINIMAL WARM-PAPER FOOTER (exact video 039.7s effect!) */}
      <footer className="minimal-footer">
        <div className="lp-container">
          <div className="mf-grid">
            <div className="mf-brand-col">
              <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 18 }}>
                <svg width="40" height="40" viewBox="0 0 40 40" fill="none" aria-hidden="true">
                  <rect width="40" height="40" rx="4" fill="#0e0e0e" />
                  <path d="M8 28L20 10L32 28" stroke="#f1eee7" strokeWidth="2.5" />
                  <path d="M14 28L20 19L26 28" stroke="#ff9100" strokeWidth="2.5" />
                </svg>
                <div style={{ fontFamily: 'var(--font-mono)', fontSize: 15, fontWeight: 600, letterSpacing: '0.04em', lineHeight: 1.15 }}>
                  MACHINA<br />SENSE-X
                </div>
              </div>
              <p className="kpi-sub" style={{ maxWidth: '32ch', marginBottom: 16 }}>
                Read-only, uncertainty-aware industrial condition monitoring. Zero actuation.
              </p>
              <ConnectorButton
                left="Launch"
                rightText="Console"
                variant="accent"
                size="sm"
                onClick={() => onOpenConsole('fleet')}
              />
            </div>

            <div className="mf-col">
              <div className="mf-col-title">System</div>
              <a href="#architecture">Architecture</a>
              <a href="#repo">The Repo</a>
              <a href="#playground">Safety Gate</a>
              <a href="#benchmarks">Benchmarks</a>
            </div>

            <div className="mf-col">
              <div className="mf-col-title">Evidence</div>
              <button type="button" onClick={() => onOpenConsole('fleet')}>Fleet Console</button>
              <button type="button" onClick={() => onOpenConsole('rul')}>PHM 2012 &amp; C-MAPSS</button>
              <button type="button" onClick={() => onOpenConsole('models')}>Model Registry</button>
              <a href="#faq">Honest Limitations</a>
            </div>
          </div>

          <div className="mf-bottom">
            <span>© 2026 MACHINASENSE-X · v1.0.0-rc4</span>
            <span>PROVISIONAL PRIVATE RESEARCH · NO SAFETY CERTIFICATION OR FIELD CLAIM</span>
          </div>
        </div>
      </footer>
    </div>
  );
}
