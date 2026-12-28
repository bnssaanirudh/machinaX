import { useCallback, useEffect, useRef, useState } from 'react';
import ConsoleApp, { ConsoleTab } from './components/ConsoleApp';
import LandingPage from './components/LandingPage';
import { AsciiCurtain } from './components/motion/AsciiCurtain';

const VALID_TABS: ConsoleTab[] = ['command', 'fleet', 'asset', 'sensors', 'investigate', 'alerts', 'rul', 'models', 'admin', 'reliability', 'twin', 'incidents'];

function parseHashRoute(): { view: 'landing' | 'console'; tab: ConsoleTab } {
  const h = window.location.hash;
  if (h.startsWith('#console')) {
    const part = h.split('/')[1] as ConsoleTab | undefined;
    const saved = sessionStorage.getItem('msx_active_tab') as ConsoleTab | null;
    const candidate = part && VALID_TABS.includes(part) ? part : (saved && VALID_TABS.includes(saved) ? saved : 'fleet');
    return { view: 'console', tab: candidate };
  }
  return { view: 'landing', tab: 'fleet' };
}

export default function App() {
  const [view, setView] = useState<'landing' | 'console'>(() => parseHashRoute().view);
  const [consoleTab, setConsoleTab] = useState<ConsoleTab>(() => parseHashRoute().tab);
  const [curtainPhase, setCurtainPhase] = useState<'idle' | 'cover' | 'reveal'>('idle');
  const [curtainLabel, setCurtainLabel] = useState<string>('SWITCHING SURFACE');
  const busyRef = useRef(false);

  const transitionTo = useCallback((nextView: 'landing' | 'console', label: string, nextTab?: ConsoleTab) => {
    const prefersReduced =
      typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prefersReduced || busyRef.current) {
      if (nextTab) {
        setConsoleTab(nextTab);
        sessionStorage.setItem('msx_active_tab', nextTab);
      }
      setView(nextView);
      window.location.hash = nextView === 'console' ? `#console/${nextTab ?? consoleTab}` : '#home';
      window.scrollTo({ top: 0, behavior: 'auto' });
      return;
    }

    busyRef.current = true;
    setCurtainLabel(label);
    setCurtainPhase('cover');

    window.setTimeout(() => {
      if (nextTab) {
        setConsoleTab(nextTab);
        sessionStorage.setItem('msx_active_tab', nextTab);
      }
      setView(nextView);
      window.location.hash = nextView === 'console' ? `#console/${nextTab ?? consoleTab}` : '#home';
      window.scrollTo({ top: 0, behavior: 'auto' });
      setCurtainPhase('reveal');

      window.setTimeout(() => {
        setCurtainPhase('idle');
        busyRef.current = false;
      }, 270);
    }, 260);
  }, [consoleTab]);

  useEffect(() => {
    const onHash = () => {
      if (window.location.hash.startsWith('#console')) {
        const parsed = parseHashRoute();
        setConsoleTab(parsed.tab);
        setView('console');
      } else if (window.location.hash === '' || window.location.hash === '#home') {
        setView('landing');
      }
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const openConsole = (tab?: string) => {
    const next = (tab && VALID_TABS.includes(tab as ConsoleTab) ? tab : 'fleet') as ConsoleTab;
    transitionTo('console', next === 'command' ? 'OPENING COMMAND CENTER' : 'OPENING FLEET CONSOLE', next);
  };

  const backHome = () => {
    transitionTo('landing', 'RETURNING TO OVERVIEW');
  };

  return (
    <>
      <AsciiCurtain phase={curtainPhase} label={curtainLabel} />
      {view === 'console' ? (
        <ConsoleApp initialTab={consoleTab} onBackHome={backHome} />
      ) : (
        <LandingPage onOpenConsole={openConsole} />
      )}
    </>
  );
}
