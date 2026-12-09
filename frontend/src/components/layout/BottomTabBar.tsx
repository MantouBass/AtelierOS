"use client";

import { useTranslations } from "next-intl";
import clsx from "clsx";
import { GLOBAL_NAV_ITEMS, isGlobalTabActive, navigateGlobalTab, type GlobalTab, type GlobalTabChange } from "./GlobalSidebar";

/**
 * Mobile global navigation at <=820px; the icon rail takes over above 820px.
 * Both remain mounted and share the same model/source; AppShell and CSS keep
 * only one surface visible and keyboard reachable.
 */
export default function BottomTabBar({
  activeTab,
  onTabChange,
}: {
  activeTab: GlobalTab;
  onTabChange: GlobalTabChange;
}) {
  const t = useTranslations("nav");
  return (
    <nav
      className="global-mobile-tabs flex-shrink-0 items-stretch overflow-x-auto border-t-2 border-glass-border bg-surface"
      aria-label={t("mainNavAria")}
    >
      {GLOBAL_NAV_ITEMS.map(({ id, icon: Icon, hash, label }) => {
        const active = isGlobalTabActive(activeTab, id);
        return (
          <button
            key={id}
            type="button"
            onClick={() => navigateGlobalTab(id, hash, onTabChange)}
            aria-label={label}
            title={label}
            aria-current={active ? "page" : undefined}
            className={clsx(
              "relative flex min-w-14 flex-1 flex-col items-center justify-center gap-1 py-2 font-semibold",
              active ? "bg-elevated text-primary" : "text-text-muted hover:bg-hover-bg hover:text-foreground"
            )}
          >
            <Icon size={19} strokeWidth={1.9} aria-hidden="true" />
            <span className="text-[11px] leading-none">{label}</span>
          </button>
        );
      })}
    </nav>
  );
}
