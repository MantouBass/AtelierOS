"use client";

import {useCallback, useEffect, useState, type ReactNode} from "react";
import {Check, Info, Loader2, Plug, RefreshCw, SlidersHorizontal, WifiOff} from "lucide-react";
import {useTranslations} from "next-intl";
import {API_URL, api} from "@/lib/api";
import {APP_VERSION, frontendBuildInfo} from "@/lib/appInfo";
import {rovingKeyDown} from "@/lib/a11y";
import {useSettingsCategory, type SettingsCategory} from "@/lib/settingsNavigation";
import {usePixelCrt} from "@/lib/pixelCrt";
import {DEFAULT_THEME, useSettingsStore, type Locale, type ThemePreset} from "@/store/settingsStore";
import LumenXBranding from "@/components/layout/LumenXBranding";
import AppRuntimeInfo, {type BackendCheckState} from "./AppRuntimeInfo";
import FFmpegSettings from "./FFmpegSettings";
import ProviderSettings from "./ProviderSettings";
import {ModeSegment} from "./SettingsControls";
import UiScaleSettings from "./UiScaleSettings";

const THEME_OPTIONS: {id: ThemePreset; name: string | Record<Locale, string>; desc: string}[] = [
  {id: "aurora-pulse", name: "themeAuroraPulse", desc: "themeAuroraPulseDesc"},
  {id: "deep-violet", name: {zh: "暗黑像素卡带", en: "Dark Pixel Cartridge"}, desc: "themeDeepVioletDesc"},
  {id: "studio-dark", name: "themeStudioDark", desc: "themeStudioDarkDesc"},
  {id: "atelier-dark", name: "themeAtelierDark", desc: "themeAtelierDarkDesc"},
  {id: "atelier-light", name: "themeAtelierLight", desc: "themeAtelierLightDesc"},
];

const AURORA_KEY = "st-aurora-bg";
const AURORA_UPDATED = "script-toolbox-aurora-bg-updated";

function useAuroraBackground() {
  const [enabled, setEnabled] = useState(true);
  const applyDim = useCallback((dim: boolean) => {
    document.documentElement.classList.toggle("ap-bg-dim", dim);
    setEnabled(!dim);
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    const syncFromRoot = () => setEnabled(!root.classList.contains("ap-bg-dim"));
    const restore = () => {
      try {
        const val = window.localStorage.getItem(AURORA_KEY);
        applyDim(val === "0" || val === "off");
      } catch {
        syncFromRoot();
      }
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key === AURORA_KEY || event.key === null) restore();
    };
    const onUpdate = (event: Event) => {
      const dim = (event as CustomEvent<{dim: boolean}>).detail?.dim;
      if (typeof dim === "boolean") applyDim(dim);
    };

    restore();
    // Older command palettes toggle the root class without emitting an event.
    const observer = new MutationObserver(syncFromRoot);
    observer.observe(root, {attributes: true, attributeFilter: ["class"]});
    window.addEventListener("storage", onStorage);
    window.addEventListener(AURORA_UPDATED, onUpdate);
    return () => {
      observer.disconnect();
      window.removeEventListener("storage", onStorage);
      window.removeEventListener(AURORA_UPDATED, onUpdate);
    };
  }, [applyDim]);

  const update = (next: boolean) => {
    const dim = !next;
    applyDim(dim);
    try { window.localStorage.setItem(AURORA_KEY, dim ? "0" : "1"); }
    catch { /* The setting still applies for this session if storage is unavailable. */ }
    window.dispatchEvent(new CustomEvent(AURORA_UPDATED, {detail: {dim}}));
  };
  return [enabled, update] as const;
}

interface SystemReport {
  dependencies?: {ffmpeg?: {available: boolean; message?: string}};
}

function Section({id, title, children}: {id: string; title: string; children: ReactNode}) {
  return (
    <section id={id} aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`} className="ap-h2 mb-4 text-lg font-bold">{title}</h2>
      {children}
    </section>
  );
}

function SettingRow({label, hint, children}: {label: string; hint: string; children: ReactNode}) {
  return (
    <div className="ap-srow flex flex-wrap items-center justify-between gap-3 py-3">
      <div className="lbl min-w-0">
        <b className="block text-sm">{label}</b>
        <small className="block text-xs text-text-secondary">{hint}</small>
      </div>
      {children}
    </div>
  );
}

function SettingSwitch({checked, onChange, label}: {checked: boolean; onChange: (next: boolean) => void; label: string}) {
  return <button type="button" role="switch" className="ap-sw shrink-0" aria-label={label}
    aria-checked={checked} onClick={() => onChange(!checked)}><i aria-hidden="true"/></button>;
}

export default function SettingsPage() {
  const t = useTranslations("settings");
  const {locale, theme, animations, setLocale, setTheme, setAnimations} = useSettingsStore();
  const [crt, setCrt] = usePixelCrt();
  const [aurora, setAurora] = useAuroraBackground();
  const [active, setActive] = useSettingsCategory();

  const [online, setOnline] = useState(true);
  const [system, setSystem] = useState<SystemReport | null>(null);
  const [systemLoading, setSystemLoading] = useState(false);
  const [systemChecked, setSystemChecked] = useState(false);
  const [backendState, setBackendState] = useState<BackendCheckState>("checking");

  useEffect(() => {
    const update = () => setOnline(typeof navigator === "undefined" ? true : navigator.onLine);
    update();
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const h = await api.healthCheck();
        setBackendState(h.ok ? "reachable" : "unreachable");
      } catch {
        setBackendState("unreachable");
      }
    })();
  }, []);

  const loadSystem = useCallback(async () => {
    setSystemLoading(true);
    try {
      const report = await api.checkSystem();
      setSystem(report);
    } catch {
      setSystem(null);
    } finally {
      setSystemLoading(false);
      setSystemChecked(true);
    }
  }, []);

  useEffect(() => {
    if (active === "about" && !systemChecked) {
      void loadSystem();
    }
  }, [active, systemChecked, loadSystem]);

  useEffect(() => {
    const onFfmpegUpdated = () => {
      if (active === "about" || systemChecked) void loadSystem();
    };
    window.addEventListener("script-toolbox-ffmpeg-updated", onFfmpegUpdated);
    return () => window.removeEventListener("script-toolbox-ffmpeg-updated", onFfmpegUpdated);
  }, [active, systemChecked, loadSystem]);

  const renderGeneral = () => (
    <Section id="general" title={t("secGeneralTitle")}>
      <SettingRow label={t("language")} hint={t("languageDesc")}>
        <ModeSegment
          value={locale}
          onChange={v => setLocale(v as Locale)}
          options={[
            {id: "zh", label: t("chinese")},
            {id: "en", label: t("english")},
          ]}
        />
      </SettingRow>

      <div className="py-3">
        <h3 className="ap-h3 text-sm font-semibold"><span className="bar" aria-hidden="true"/>{t("theme")}</h3>
        <p className="ap-sub mb-3 text-xs text-text-secondary">{t("themeDesc")}</p>
        <div className="ap-themes grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-5" role="radiogroup" aria-label={t("theme")} onKeyDown={rovingKeyDown}>
          {THEME_OPTIONS.map(preset => (
            <button
              key={preset.id}
              type="button"
              role="radio"
              aria-checked={theme === preset.id}
              tabIndex={theme === preset.id ? 0 : -1}
              onClick={() => setTheme(preset.id)}
              data-theme-preview={preset.id}
              className={`ap-tcard relative min-w-0 text-left${theme === preset.id ? " is-on" : ""}`}
            >
              <span className="sw4" aria-hidden="true"><i/><i/><i/><i/><i/></span>
              <span className="nm block">{typeof preset.name === "string" ? t(preset.name) : preset.name[locale]}{preset.id === DEFAULT_THEME && (locale === "zh" ? "（默认）" : " (default)")}</span>
              <span className="ds block">{t(preset.desc)}</span>
              {theme === preset.id && <span className="tick" aria-hidden="true"><Check size={12}/></span>}
            </button>
          ))}
        </div>
      </div>

      <UiScaleSettings/>
      <SettingRow label={locale === "zh" ? "极光背景光效" : "Aurora background glow"}
        hint={locale === "zh" ? "关闭后将极光背景降至 15% 强度，不影响内容或界面动效。" : "When off, the aurora dims to 15% without changing content or transitions."}>
        <SettingSwitch checked={aurora} onChange={setAurora} label="极光背景光效"/>
      </SettingRow>
      <SettingRow label="CRT 像素扫描线" hint="在暗黑像素工坊界面叠加轻微纹理，不影响图片或视频原色。也可在导航栏快速开关。">
        <SettingSwitch checked={crt} onChange={setCrt} label="切换 CRT 像素扫描线"/>
      </SettingRow>
      <SettingRow label={t("motionLabel")} hint={t("motionHint")}>
        <div className="flex items-center gap-2">
          <span className="text-xs text-text-secondary" title={t("motionSub")}>{animations ? t("motionOn") : t("motionReduced")}</span>
          <SettingSwitch checked={animations} onChange={setAnimations} label={t("motionToggleAria")}/>
        </div>
      </SettingRow>
    </Section>
  );

  const renderAbout = () => {
    const ff = system?.dependencies?.ffmpeg;
    const aboutRows: {k: string; v: string}[] = [
      {k: t("aboutBackendApi"), v: API_URL},
      {k: "工坊默认输出", v: "ComfyUI/output/<插件专属目录>（各工坊顶栏「打开目录」直达）"},
    ];
    return (
      <Section id="about" title={t("secAboutTitle")}>
        <div className="mb-6 flex flex-col items-start gap-3 border-b border-glass-border pb-6">
          <LumenXBranding size="md" showSlogan={false}/>
          <p className="font-display atelier-display text-base italic leading-snug text-accent">
            “从创意到成片交付”
          </p>
          <div className="font-mono text-[0.625rem] uppercase tracking-[0.08em] text-text-muted">
            版本 {APP_VERSION.replace(/^v/, "")} · {frontendBuildInfo().modeLabel}
          </div>
          <p className="max-w-md text-[0.78125rem] leading-relaxed text-text-secondary">
            {t("aboutTagline")}
          </p>
        </div>

        <AppRuntimeInfo backendState={backendState}/>
        <FFmpegSettings/>

        <div className="mb-3 font-mono text-[0.59375rem] uppercase tracking-[0.1em] text-text-muted">
          技术信息
        </div>
        <div className="space-y-0">
          {aboutRows.map(r => (
            <div key={r.k} className="flex items-center justify-between gap-3 border-b border-glass-border py-2.5 text-[0.78125rem] last:border-b-0">
              <span className="shrink-0 text-text-secondary">{r.k}</span>
              <span className="truncate text-right font-mono text-[0.71875rem] text-foreground">{r.v}</span>
            </div>
          ))}
          <div className="flex items-center justify-between gap-3 border-b border-glass-border py-2.5 text-[0.78125rem] last:border-b-0">
            <span className="shrink-0 text-text-secondary">FFmpeg</span>
            <span className="truncate text-right font-mono text-[0.71875rem]">
              {systemLoading ? (
                <span className="inline-flex items-center gap-1.5 text-text-muted">
                  <Loader2 size={12} className="animate-spin"/> {t("ffmpegChecking")}
                </span>
              ) : ff ? (
                ff.available ? (
                  <span className="text-status-completed-fg" title={ff.message}>{t("ffmpegAvailable")}</span>
                ) : (
                  <span className="text-status-processing-fg" title={ff.message}>{t("ffmpegMissing")}</span>
                )
              ) : (
                <span className="text-text-muted">{t("ffmpegUnknown")}</span>
              )}
            </span>
          </div>
        </div>
        <div className="flex justify-end pt-4">
          <button
            type="button"
            onClick={loadSystem}
            disabled={systemLoading}
            className="flex items-center gap-2 rounded-md border border-glass-border bg-surface px-3 py-1.5 text-xs text-text-secondary transition-colors hover:text-foreground disabled:opacity-50"
          >
            {systemLoading ? <Loader2 size={13} className="animate-spin"/> : <RefreshCw size={13}/>}
            {t("recheck")}
          </button>
        </div>
      </Section>
    );
  };

  const renderActive = () => {
    switch (active) {
      case "general": return renderGeneral();
      case "apikeys": return <ProviderSettings/>;
      case "about": return renderAbout();
      default: return null;
    }
  };

  const CATEGORY_TITLE: Record<SettingsCategory, string> = {
    general: t("eyebrowGeneral"),
    apikeys: t("eyebrowApikeys"),
    about: t("eyebrowAbout"),
  };

  const TABS = [
    {id: "general", label: t("tabGeneral"), Icon: SlidersHorizontal},
    {id: "apikeys", label: t("eyebrowApikeys"), Icon: Plug},
    {id: "about", label: t("eyebrowAbout"), Icon: Info},
  ] as const;

  return (
    <div className="ui-settings settings-scroll h-full min-h-0 min-w-0">
      <div className="ap-wrap mx-auto w-full p-4">
        <header className="ap-glass ap-hero p-5">
          <div className="ap-hero-left">
            <div className="min-w-0">
              <p className="ap-eyebrow">SETTINGS · {CATEGORY_TITLE[active]}</p>
              <h1 className="ap-h1 text-2xl font-semibold">{t("title")}</h1>
              <p className="ap-sub text-sm text-text-secondary">{locale === "zh"
                ? "在线 API 与本机 ComfyUI 连接统一在“API供应商”中管理，热插拔工坊直接复用已配置的供应商。"
                : "Manage online APIs and local ComfyUI connections in API Providers and reuse them across studios."}</p>
            </div>
          </div>
        </header>

        <div className="ap-settings mt-4 grid items-start gap-4 md:grid-cols-[11rem_minmax(0,1fr)]">
          <nav className="ap-glass ap-snav flex min-w-0 flex-col gap-1 p-2" role="tablist" aria-label={t("tabsAria")} aria-orientation="vertical" onKeyDown={rovingKeyDown}>
            {TABS.map(({id, label, Icon}) => (
              <button
                key={id}
                id={`settings-tab-${id}`}
                type="button"
                role="tab"
                aria-selected={active === id}
                aria-controls="settings-panel"
                tabIndex={active === id ? 0 : -1}
                onClick={() => setActive(id)}
                className={`flex items-center gap-2 border px-3 py-2 text-left text-sm ${active === id ? "is-on border-primary/40 text-primary" : "border-transparent text-text-secondary"}`}
              >
                <Icon size={16} aria-hidden="true"/>{label}
              </button>
            ))}
          </nav>

          <div id="settings-panel" role="tabpanel" aria-labelledby={`settings-tab-${active}`} className="ap-glass ap-ssection min-w-0 p-5">
            {!online && (
              <div role="status" className="ap-alert amber mb-4 flex items-center gap-3">
                <WifiOff size={18} className="shrink-0" aria-hidden="true"/>
                <div>
                  <b className="block text-sm">{t("offlineTitle")}</b>
                  <p className="text-xs">{t("offlineBody")}</p>
                </div>
              </div>
            )}
            {renderActive()}
          </div>
        </div>
      </div>
    </div>
  );
}
