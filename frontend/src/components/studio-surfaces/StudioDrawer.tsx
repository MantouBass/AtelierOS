import {useContext, useEffect, useRef, type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {X} from 'lucide-react';
import {pauseStudioMedia, StudioVisibleContext} from '@/lib/studioVisibility';
import {BUTTON} from './types';

type DrawerProps = {
  title: string;
  icon?: ReactNode;
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  closeLabel?: string;
  closeDisabled?: boolean;
};

function DrawerContent({title, icon, onClose, children, closeLabel, closeDisabled}: Omit<DrawerProps, 'open'>) {
  const dialog = useRef<HTMLDialogElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const backdropMouseDown = useRef(false);

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    const trigger = document.activeElement;
    if (typeof element.showModal === 'function') element.showModal();
    else element.setAttribute('open', '');
    close.current?.focus();
    if (!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      element.animate?.([{transform: 'translateX(100%)'}, {transform: 'translateX(0)'}], {
        duration: 160, easing: 'ease-out',
      });
    }
    return () => {
      pauseStudioMedia(element);
      if (element.open) {
        if (typeof element.close === 'function') element.close();
        else element.removeAttribute('open');
      }
      if (trigger instanceof HTMLElement && trigger.isConnected && !trigger.closest('[aria-hidden="true"]')) trigger.focus();
    };
  }, []);

  return createPortal(<dialog ref={dialog} aria-modal="true" aria-label={title}
    onCancel={event => { event.preventDefault(); if (!closeDisabled) onClose(); }}
    onKeyDown={event => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      if (!closeDisabled) onClose();
    }}
    onMouseDown={event => { backdropMouseDown.current = event.target === event.currentTarget; }}
    onClick={event => {
      const fromBackdrop = backdropMouseDown.current;
      backdropMouseDown.current = false;
      if (!closeDisabled && fromBackdrop && event.target === event.currentTarget) onClose();
    }}
    className="px-panel fixed inset-y-0 left-auto right-0 z-50 m-0 h-dvh max-h-none w-[92vw] max-w-[440px] overflow-hidden p-0 text-foreground backdrop:bg-overlay">
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex min-h-14 shrink-0 items-center justify-between gap-3 border-b-2 border-glass-border bg-elevated px-4 py-2">
        <h2 className="flex min-w-0 items-center gap-2.5 break-words text-sm font-bold text-primary">{icon}{title}</h2>
        <button ref={close} type="button" className={BUTTON + ' shrink-0'} aria-label={closeLabel ?? `关闭${title}`}
          disabled={closeDisabled} onClick={onClose}><X size={16} aria-hidden="true"/></button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-4">{children}</div>
    </div>
  </dialog>, document.body);
}

export default function StudioDrawer({open, ...props}: DrawerProps) {
  const studioVisible = useContext(StudioVisibleContext);
  return studioVisible && open ? <DrawerContent {...props}/> : null;
}
