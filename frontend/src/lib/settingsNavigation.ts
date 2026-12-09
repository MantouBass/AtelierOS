import {useEffect, useState} from 'react';

export type SettingsCategory = 'general' | 'apikeys' | 'about';

export function settingsCategoryFromHash(hash: string): SettingsCategory {
  if (hash.startsWith('#/settings/providers') || hash.startsWith('#/settings/apikeys')) return 'apikeys';
  const category = hash.replace('#/settings/', '');
  return (['about', 'general'].includes(category) ? category : 'general') as SettingsCategory;
}

export function useSettingsCategory() {
  const [active, setActive] = useState<SettingsCategory>(() =>
    settingsCategoryFromHash(typeof window === 'undefined' ? '' : window.location.hash),
  );
  useEffect(() => {
    const changed = () => setActive(settingsCategoryFromHash(window.location.hash));
    window.addEventListener('hashchange', changed);
    return () => window.removeEventListener('hashchange', changed);
  }, []);
  return [active, setActive] as const;
}
