"use client";

import GlobalTopBar from "./GlobalTopBar";
import CommandPalette from "./CommandPalette";
import { GLOBAL_NAV_ITEMS, navigateGlobalTab, type GlobalTab, type GlobalTabChange } from "./GlobalSidebar";
import OfflineBanner from "./OfflineBanner";

interface AppShellProps {
  activeTab: GlobalTab;
  onTabChange: GlobalTabChange;
  children: React.ReactNode;
}

export default function AppShell({ activeTab, onTabChange, children }: AppShellProps) {
  return (
    <div className="ui-app-shell ap-app flex h-full w-full min-h-0 min-w-0 flex-col overflow-hidden">
      <OfflineBanner />
      <GlobalTopBar activeTab={activeTab} onTabChange={onTabChange}
        onOpenCommandPalette={() => window.dispatchEvent(new CustomEvent('script-toolbox-open-cmd'))} />
      <CommandPalette activeTab={activeTab} onNavigate={id =>
        navigateGlobalTab(id, GLOBAL_NAV_ITEMS.find(n => n.id === id)?.hash ?? '#/plugins', onTabChange)} />
      <div className="ap-stage flex min-h-0 min-w-0 flex-1">
        <div className="ui-shell-content relative min-h-0 min-w-0 flex-1 overflow-y-auto">{children}</div>
      </div>
    </div>
  );
}
