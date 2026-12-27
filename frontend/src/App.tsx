import { useCallback, useEffect, useRef, useState } from 'react';
import ConsoleApp, { ConsoleTab } from './components/ConsoleApp';
import LandingPage from './components/LandingPage';
import { AsciiCurtain } from './components/motion/AsciiCurtain';

export default function App() {
  const [view, setView] = useState<'landing' | 'console'>(() =>
    window.location.hash.startsWith('#console') ? 'console' : 'landing'
  );
  const [consoleTab, setConsoleTab] = useState<ConsoleTab>('fleet');
  const [curtainPhase, setCurtainPhase] = useState<'idle' | 'cover' | 'reveal'>('idle');
  const [curtainLabel, setCurtainLabel] = useState<string>('SWITCHING SURFACE');
  const busyRef = useRef(false);

  const transitionTo = useCallback((nextView: 'landing' | 'console', label: string, nextTab?: ConsoleTab) => {
    const prefersReduced =
      typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prefersReduced || busyRef.current) {
      if (nextTab) setConsoleTab(nextTab);
      setView(nextView);
      window.location.hash = nextView === 'console' ? '#console' : '#home';
      window.scrollTo({ top: 0, behavior: 'auto' });
      return;
    }

    busyRef.current = true;
    setCurtainLabel(label);
    setCurtainPhase('cover');

    window.setTimeout(() => {
      if (nextTab) setConsoleTab(nextTab);
      setView(nextView);
      window.location.hash = nextView === 'console' ? '#console' : '#home';
      window.scrollTo({ top: 0, behavior: 'auto' });
      setCurtainPhase('reveal');

      window.setTimeout(() => {
        setCurtainPhase('idle');
        busyRef.current = false;
      }, 270);
    }, 260);
  }, []);

  useEffect(() => {
    const onHash = () => {
      if (window.location.hash.startsWith('#console')) setView('console');
      else if (window.location.hash === '' || window.location.hash === '#home') setView('landing');
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const openConsole = (tab?: string) => {
    const allowed: ConsoleTab[] = ['command', 'fleet', 'asset', 'sensors', 'investigate', 'alerts', 'rul', 'models', 'admin', 'reliability', 'twin', 'incidents'];
    const next = (tab && allowed.includes(tab as ConsoleTab) ? tab : 'fleet') as ConsoleTab;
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
