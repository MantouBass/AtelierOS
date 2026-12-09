'use client';

import {useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent} from 'react';
import {createPortal} from 'react-dom';
import {Check, ChevronDown, Search, X} from 'lucide-react';
import styles from './ModelSelect.module.css';

type ModelOption = string | number | {value: string; label?: string; description?: string; disabled?: boolean};
interface Choice {value: string; label: string; description?: string; disabled?: boolean; custom?: boolean}
interface Props {
  value: string;
  options: readonly ModelOption[];
  onChange: (value: string) => void;
  ariaLabel: string;
  placeholder?: string;
  allowCustom?: boolean;
  allowEmpty?: boolean;
  emptyLabel?: string;
  disabled?: boolean;
  maxLength?: number;
  className?: string;
}

/** Keep menus outside scrolling panels and inside a native dialog's top layer. */
export default function ModelSelect({value, options, onChange, ariaLabel, placeholder = '选择模型', allowCustom = false, allowEmpty = false, emptyLabel = '不指定模型', disabled = false, maxLength = 1024, className = ''}: Props) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const [position, setPosition] = useState<CSSProperties>({visibility: 'hidden'});
  const choices = useMemo(() => {
    const rows = new Map<string, Choice>();
    if (allowEmpty) rows.set('', {value: '', label: emptyLabel});
    for (const option of options) {
      const row = typeof option === 'object' ? {...option, label: option.label || option.value} : {value: String(option), label: String(option)};
      rows.set(row.value, row);
    }
    if (value && !rows.has(value)) rows.set(value, {value, label: value, description: '当前值 · 未在已读取的列表中'});
    return Array.from(rows.values());
  }, [options, value, allowEmpty, emptyLabel]);
  const selected = choices.find(row => row.value === value);
  const filtered = useMemo(() => {
    const term = query.trim().toLocaleLowerCase();
    const rows = choices.filter(row => !term || [row.label, row.value, row.description || ''].some(text => text.toLocaleLowerCase().includes(term)));
    if (allowCustom && query.trim() && !choices.some(row => row.value === query.trim())) {
      rows.push({value: query.trim(), label: query.trim(), description: '使用手动填写的模型名称', custom: true});
    }
    return rows;
  }, [choices, query, allowCustom]);

  function close(restoreFocus = false) {
    setOpen(false);
    if (restoreFocus) trigger.current?.focus({preventScroll: true});
  }
  function show() {
    if (disabled) return;
    setQuery('');
    const index = choices.findIndex(row => row.value === value && !row.disabled);
    setActive(index >= 0 ? index : choices.findIndex(row => !row.disabled));
    setPosition({visibility: 'hidden'});
    setOpen(true);
  }
  function choose(row: Choice) {
    if (row.disabled) return;
    onChange(row.value);
    close(true);
  }
  function moveFocusAfterTrigger(backward: boolean) {
    const button = trigger.current;
    if (!button) return;
    const dialog = button.closest('dialog[open], [role="dialog"], [aria-modal="true"]');
    const scope = dialog || document.body;
    const elements = Array.from(scope.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex="0"]'))
      .filter(node => node.tabIndex >= 0 && node.getClientRects().length > 0 && !popup.current?.contains(node) && !node.closest('[inert]'));
    const index = elements.indexOf(button);
    let next = index + (backward ? -1 : 1);
    if (dialog && elements.length) next = (next + elements.length) % elements.length;
    (elements[next] || button).focus({preventScroll: true});
  }
  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    // A popup's Escape/Enter must not reach a parent dialog or generation shortcut.
    event.stopPropagation();
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    if (event.key === 'Escape') {event.preventDefault(); close(true); return;}
    if (event.key === 'Tab') {event.preventDefault(); close(); moveFocusAfterTrigger(event.shiftKey); return;}
    if (event.key === 'Enter') {
      event.preventDefault();
      const row = filtered[active];
      if (row) choose(row);
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    // Home/End still edit the search text when the user is typing.
    if ((event.key === 'Home' || event.key === 'End') && event.target === search.current) return;
    event.preventDefault();
    const enabled = filtered.map((row, index) => row.disabled ? -1 : index).filter(index => index >= 0);
    if (!enabled.length) return;
    const index = enabled.indexOf(active);
    const next = event.key === 'Home' ? enabled[0] : event.key === 'End' ? enabled[enabled.length - 1] : enabled[(index + (event.key === 'ArrowDown' ? 1 : -1) + enabled.length) % enabled.length];
    setActive(next);
  }

  useLayoutEffect(() => {
    if (!open) return;
    function place() {
      const rect = trigger.current?.getBoundingClientRect();
      if (!rect) return;
      const viewportWidth = document.documentElement.clientWidth;
      const viewportHeight = window.innerHeight;
      const scale=(parseFloat(getComputedStyle(document.documentElement).fontSize)||16)/16;
      const gap=6*scale,edge=12;
      const width = Math.max(0,Math.min(Math.max(rect.width, 480*scale), viewportWidth - edge*2));
      const below = viewportHeight - rect.bottom - gap - edge;
      const above = rect.top - gap - edge;
      const upwards = below < 280*scale && above > below;
      const available=upwards?above:below;
      const placement=available<100?{top:edge}:{...(upwards ? {bottom: viewportHeight - rect.top + gap} : {top: rect.bottom + gap})};
      setPosition({width, left: Math.max(edge, Math.min(rect.left, viewportWidth - width - edge)), maxHeight:Math.max(0,Math.min(480*scale,available<100?viewportHeight-edge*2:available)), ...placement});
    }
    place();
    search.current?.focus({preventScroll: true});
    const outside = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!trigger.current?.contains(target) && !popup.current?.contains(target)) close();
    };
    const scroll = (event: Event) => {if (!popup.current?.contains(event.target as Node)) close();};
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('scroll', scroll, true);
    window.addEventListener('resize', place);
    window.addEventListener('script-toolbox-ui-scale', place);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('scroll', scroll, true);
      window.removeEventListener('resize', place);
      window.removeEventListener('script-toolbox-ui-scale', place);
    };
  }, [open]);
  useEffect(() => {if (disabled) setOpen(false);}, [disabled]);
  useEffect(() => {
    if (open) document.getElementById(id + '-option-' + active)?.scrollIntoView({block: 'nearest'});
  }, [open, active, id]);

  return <span className={`${styles.root} ${className}`}>
    <button ref={trigger} type="button" className={styles.trigger} aria-label={ariaLabel} aria-haspopup="listbox" aria-expanded={open} aria-controls={open ? id + '-list' : undefined} disabled={disabled} title={value || placeholder}
      onClick={() => open ? close() : show()}
      onKeyDown={event => {
        if (['ArrowDown', 'ArrowUp'].includes(event.key)) {event.preventDefault(); event.stopPropagation(); show();}
        if (event.key === 'Escape' && open) {event.preventDefault(); event.stopPropagation(); close(true);}
      }}>
      <span className={value ? styles.value : styles.placeholder}>{selected?.label || value || placeholder}</span>
      <ChevronDown size={16} aria-hidden="true" className={open ? styles.chevronOpen : styles.chevron}/>
    </button>
    {open && createPortal(<div ref={popup} className={styles.popup} style={position} onKeyDown={onKeyDown} onClick={event => event.stopPropagation()}>
      <div className={styles.searchRow}>
        <Search size={16} aria-hidden="true"/>
        <input ref={search} role="combobox" aria-label={'搜索' + ariaLabel} aria-expanded="true" aria-autocomplete="list" aria-controls={id + '-list'} aria-activedescendant={filtered[active] ? id + '-option-' + active : undefined}
          value={query} maxLength={maxLength} placeholder={allowCustom ? '搜索列表，或填写模型名称…' : '输入关键词搜索…'}
          onChange={event => {
            setQuery(event.target.value);
            // The first enabled match is the default keyboard choice after filtering.
            const term = event.target.value.trim().toLocaleLowerCase();
            const matches = choices.filter(row => !term || [row.label, row.value, row.description || ''].some(text => text.toLocaleLowerCase().includes(term)));
            setActive(matches.findIndex(row => !row.disabled) < 0 ? matches.length : matches.findIndex(row => !row.disabled));
          }}/>
        <button type="button" className={styles.close} aria-label="关闭模型列表" onClick={() => close(true)}><X size={16}/></button>
      </div>
      <div className={styles.caption}><span>{ariaLabel}</span><span>{filtered.length} 项</span></div>
      <div id={id + '-list'} role="listbox" aria-label={ariaLabel} className={styles.list}>
        {filtered.map((row, index) => <div key={row.value} id={id + '-option-' + index} role="option" aria-selected={row.value === value} aria-disabled={row.disabled || undefined}
          className={`${styles.option} ${row.value === value ? styles.selected : ''} ${index === active ? styles.active : ''} ${row.disabled ? styles.disabled : ''}`}
          title={row.value || row.label} onPointerMove={() => {if (!row.disabled) setActive(index);}} onMouseDown={event => event.preventDefault()} onClick={() => choose(row)}>
          <span className={styles.optionBody}><span className={styles.filename}>{row.label}</span>{row.description && <span className={styles.description}>{row.description}</span>}</span>
          {row.value === value && <Check size={16} aria-hidden="true"/>}
        </div>)}
        {!filtered.length && <p className={styles.empty}>没有匹配的模型{allowCustom ? '，可填写完整名称。' : '，请换个关键词。'}</p>}
      </div>
      {allowCustom && <div className={styles.footer}>选择列表项后才会更换模型；手动名称须与 ComfyUI / 供应商中的名称一致。</div>}
    </div>, trigger.current?.closest('dialog[open]') || document.body)}
  </span>;
}
