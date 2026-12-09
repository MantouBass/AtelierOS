'use client';

import {useCallback, useEffect, useId, useMemo, useRef, useState} from 'react';
import {Search} from 'lucide-react';
import {useSettingsStore} from '@/store/settingsStore';
import {GLOBAL_NAV_ITEMS, requestNewProject, type GlobalTab} from './GlobalSidebar';

type Props = {activeTab: GlobalTab; onNavigate: (tab: GlobalTab) => void};
type Command = {id: string; group: string; label: string; hint: string; keywords: string; run: () => void};
const BG_KEY = 'st-aurora-bg';

function restoreBackground() {
  try {
    const val = window.localStorage.getItem(BG_KEY);
    document.documentElement.classList.toggle('ap-bg-dim', val === '0' || val === 'off');
  } catch { /* The current session still works without storage. */ }
}

function toggleBackground() {
  const dim = document.documentElement.classList.toggle('ap-bg-dim');
  try { window.localStorage.setItem(BG_KEY, dim ? '0' : '1'); } catch { /* Session only. */ }
  window.dispatchEvent(new CustomEvent('script-toolbox-aurora-bg-updated', { detail: { dim } }));
}

function toggleMotion() {
  const {animations, setAnimations} = useSettingsStore.getState();
  setAnimations(!animations);
}

function CommandDialog({activeTab, onNavigate, onClose}: Props & {onClose: () => void}) {
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const listId = useId();
  const matches = useMemo(() => {
    const commands: Command[] = [
      ...GLOBAL_NAV_ITEMS.map(({id, label, hash, description, section}) => ({
        id, group: '跳转', label, hint: id === activeTab ? '当前页' : hash,
        keywords: `${section} ${description} ${hash}`, run: () => onNavigate(id),
      })),
      {id: 'motion', group: '偏好', label: '切换过渡动效', hint: '全开 / 精简', keywords: '动画 animations', run: toggleMotion},
      {id: 'aurora', group: '偏好', label: '切换极光背景', hint: '开 / 关', keywords: '背景 aurora', run: toggleBackground},
      {id: 'new-project', group: '项目', label: '新建项目', hint: '↵', keywords: '创建 project', run: () => requestNewProject(activeTab, () => onNavigate('hall'))},
    ];
    const term = query.trim().toLowerCase();
    return commands.filter(c => `${c.group} ${c.label} ${c.id} ${c.keywords}`.toLowerCase().includes(term));
  }, [activeTab, onNavigate, query]);

  const execute = useCallback((command: Command) => {
    onClose();
    command.run();
  }, [onClose]);

  useEffect(() => {
    const previous = document.activeElement;
    inputRef.current?.focus();
    return () => { if (previous instanceof HTMLElement && previous.isConnected) previous.focus({preventScroll: true}); };
  }, []);

  useEffect(() => {
    document.getElementById(`${listId}-${selected}`)?.scrollIntoView?.({block: 'nearest'});
  }, [listId, selected, query]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.ctrlKey || event.metaKey || event.altKey) return;
      switch (event.key) {
        case 'Escape': onClose(); break;
        case 'ArrowDown':
        case 'ArrowUp': {
          const step = event.key === 'ArrowDown' ? 1 : -1;
          if (matches.length) setSelected(i => (i + step + matches.length) % matches.length);
          break;
        }
        case 'Enter':
          if (event.target === closeRef.current) return;
          if (!event.repeat && matches[selected]) execute(matches[selected]);
          break;
        case 'Tab':
          (document.activeElement === inputRef.current ? closeRef : inputRef).current?.focus();
          break;
        default: return;
      }
      event.preventDefault();
      event.stopPropagation();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [matches, selected, execute, onClose]);

  return (
    <div className="ap-cmd" role="dialog" aria-modal="true" aria-label="命令面板">
      <div className="ap-cmd-ci">
        <Search size={17} aria-hidden="true" />
        <input ref={inputRef} role="combobox" aria-label="搜索命令" aria-expanded="true" aria-autocomplete="list"
          aria-controls={listId} aria-activedescendant={matches[selected] ? `${listId}-${selected}` : undefined}
          autoComplete="off" placeholder="跳转、搜索项目、执行命令…" value={query}
          onChange={event => { setQuery(event.target.value); setSelected(0); }} />
        <button ref={closeRef} type="button" className="ap-chip" aria-label="关闭命令面板" onClick={onClose}>ESC</button>
      </div>
      <div className="ap-cmd-list" id={listId} role="listbox" aria-label="匹配的命令">
        {matches.map((command, index) => (
          <button key={command.id} type="button" role="option" tabIndex={-1} id={`${listId}-${index}`}
            className={index === selected ? 'ap-cmd-item is-on' : 'ap-cmd-item'} aria-selected={index === selected}
            onMouseEnter={() => setSelected(index)} onMouseDown={event => event.preventDefault()} onClick={() => execute(command)}>
            <span className="g">{command.group}</span><span>{command.label}</span><span className="k">{command.hint}</span>
          </button>
        ))}
      </div>
      {!matches.length && <p role="status" className="px-4 py-2 text-sm text-text-muted">没有匹配的命令</p>}
      <div className="ap-cmd-foot">↑↓ 选择 / ↵ 执行 / ESC 关闭</div>
    </div>
  );
}

export function CommandPalette(props: Props) {
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  useEffect(() => {
    restoreBackground();
    const show = () => setOpen(true);
    const shortcut = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.shiftKey || event.altKey || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') return;
      event.preventDefault();
      if (!event.repeat) show();
    };
    window.addEventListener('keydown', shortcut);
    window.addEventListener('script-toolbox-open-cmd', show);
    return () => {
      window.removeEventListener('keydown', shortcut);
      window.removeEventListener('script-toolbox-open-cmd', show);
    };
  }, []);

  return (
    <div className={open ? 'ap-cmd-mask is-on' : 'ap-cmd-mask'} hidden={!open} aria-hidden={!open}
      onClick={event => { if (event.target === event.currentTarget) close(); }}>
      {open && <CommandDialog {...props} onClose={close} />}
    </div>
  );
}

export default CommandPalette;
