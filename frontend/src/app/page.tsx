"use client";

import {useCallback, useEffect, useLayoutEffect, useRef, useState} from "react";
import dynamic from "next/dynamic";
import AppShell from "@/components/layout/AppShell";
import {GLOBAL_NAV_ITEMS, navigateGlobalTab, type GlobalTab} from "@/components/layout/GlobalSidebar";
import {pauseStudioMedia, StudioVisibleContext} from "@/lib/studioVisibility";

// Keep the lazy boundary typed while the center's matching route props land independently.
export interface StudioPluginCenterProps {
  pluginId?: string;
  initialView?: 'hub' | 'workspace';
  routeView?: 'plugins' | 'hall' | 'workspace';
  onRouteViewChange?: (view: 'plugins' | 'hall' | 'workspace', pluginId?: string) => void;
}

const BootGatePage = dynamic(() => import("@/components/layout/BootGatePage"), {ssr: false});
const SettingsPage = dynamic(() => import("@/components/settings/SettingsPage"), {ssr: false});
const StudioPluginCenter = dynamic<StudioPluginCenterProps>(() => import("@/components/modules/studio-plugins/StudioPluginCenter"), {ssr: false});

const RETIRED_TO_PLUGINS = /^#\/(?:playground|studio\/editor|tasks|new-project|project|series|library|agents|skills)(?:[/?#]|$)/;
const PLUGIN_ROUTE = /^#\/plugins(?:\/([a-zA-Z0-9][a-zA-Z0-9_-]{0,79}))?$/;

interface HomeRoute {
  view: GlobalTab;
  pluginId?: string;
}

export default function Home() {
  const [route, setRoute] = useState<HomeRoute | null>(null);
  const [pluginsMounted, setPluginsMounted] = useState(false);
  const studioRoot = useRef<HTMLDivElement>(null);
  const studioVisible = route?.view === 'plugins' || route?.view === 'hall' || route?.view === 'workspace';

  useLayoutEffect(() => {
    try {
      const bg = window.localStorage.getItem('st-aurora-bg');
      document.documentElement.classList.toggle('ap-bg-dim', bg === '0' || bg === 'off');
    } catch { /* Storage is optional. Keep the current session background. */ }
  }, []);

  useLayoutEffect(() => {
    if (!studioVisible) pauseStudioMedia(studioRoot.current);
  }, [studioVisible]);

  const navigate = useCallback((view: GlobalTab, pluginId?: string) => {
    // Keep the selected plugin host mounted while another tab is active.
    setRoute(previous => ({view, pluginId: view === 'plugins' ? pluginId : pluginId ?? previous?.pluginId}));
    if (view === 'plugins' || view === 'hall' || view === 'workspace') setPluginsMounted(true);
  }, []);

  useEffect(() => {
    function readRoute() {
      const {hash} = window.location;
      if (RETIRED_TO_PLUGINS.test(hash)) {
        window.history.replaceState(window.history.state, '', '#/plugins');
        navigate('plugins');
        return;
      }
      const plugin = PLUGIN_ROUTE.exec(hash);
      if (plugin) {
        navigate('plugins', plugin[1]);
        return;
      }
      const view = hash.startsWith('#/settings/') ? 'settings' : GLOBAL_NAV_ITEMS.find(item => item.hash === hash)?.id;
      navigate(view ?? 'plugins');
    }

    readRoute();
    window.addEventListener('hashchange', readRoute);
    return () => window.removeEventListener('hashchange', readRoute);
  }, [navigate]);

  const onTabChange = (view: GlobalTab) => {
    const pluginId = view === 'plugins' && !studioVisible ? route?.pluginId : undefined;
    navigate(view, pluginId);
    if (pluginId) return `#/plugins/${pluginId}`;
  };
  const switchTab = (view: GlobalTab) => navigateGlobalTab(view, `#/${view}`, onTabChange);

  return (
    <main className="relative h-screen w-screen bg-background flex flex-col">
      <div className="atelier-page-bloom" aria-hidden="true"/>
      <div className="atelier-page-grain" aria-hidden="true"/>
      <div className="ap-aurora" aria-hidden="true">
        <div className="ap-blob b1"/><div className="ap-blob b2"/><div className="ap-blob b3"/>
        <div className="ap-grid" id="aGrid"/>
        <div className="ap-beam"/><div className="ap-beam b2"/>
        <div className="ap-scan"/><div className="ap-vig"/><div className="ap-noise"/>
      </div>
      <div className="relative z-10 flex-1 overflow-hidden">
        <AppShell activeTab={route?.view ?? 'plugins'} onTabChange={onTabChange}>
          {route?.view === 'boot' && <BootGatePage onEnterHub={() => switchTab('plugins')} />}
          {route && (pluginsMounted || studioVisible) && (
            <div ref={studioRoot} className={studioVisible ? 'h-full min-h-0' : 'hidden'} aria-hidden={!studioVisible}
              onPlayCapture={event => {
                if (!studioVisible && event.target instanceof HTMLMediaElement) {
                  event.stopPropagation();
                  event.target.pause();
                }
              }}>
              <StudioVisibleContext.Provider value={studioVisible}>
                <StudioPluginCenter pluginId={route.pluginId}
                  initialView={route.view === 'workspace' ? 'workspace' : 'hub'}
                  routeView={studioVisible ? (route.view as 'plugins' | 'hall' | 'workspace') : undefined}
                  onRouteViewChange={(view, nextPluginId) => {
                    navigate(view, nextPluginId ?? route.pluginId);
                    window.location.hash = view === 'plugins' && nextPluginId ? `#/plugins/${nextPluginId}` : `#/${view}`;
                  }} />
              </StudioVisibleContext.Provider>
            </div>
          )}
          {route?.view === 'settings' && <SettingsPage/>}
        </AppShell>
      </div>
    </main>
  );
}
