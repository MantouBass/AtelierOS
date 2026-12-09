/**
 * Aurora Pulse L2 动效：聚光坐标 / 磁性按钮 / 点击水波 / 滑动指示器 / 数字滚动。
 * 指示器几何独立于主题；指针装饰只在支持动效的极光主题下执行。
 */
const ACTIVE = 'aurora-pulse';
let disposeMotion: (() => void) | undefined;
let reducedMotion: MediaQueryList | undefined;

function enabled() {
  const h = document.documentElement;
  return h.classList.contains(ACTIVE) && !h.classList.contains('no-motion') && !reducedMotion?.matches;
}

function pointerTarget(event: PointerEvent, selector: string) {
  if (!enabled() || !(event.target instanceof Element)) return null;
  return event.target.closest<HTMLElement>(selector);
}

/** 在 document 委托，后挂载的 React 节点不需要重新扫描。 */
function bindPointerMotion(root: Document) {
  let pending: {target: Element; x: number; y: number; touch: boolean} | null = null;
  let frame: number | null = null;
  let magnet: HTMLElement | null = null;
  let tilted: HTMLElement | null = null;
  let grid: HTMLElement | null = null;

  const reset = () => {
    if (frame !== null) window.cancelAnimationFrame(frame);
    frame = null;
    pending = null;
    if (magnet) magnet.style.transform = '';
    if (tilted) tilted.style.transform = '';
    if (grid) grid.style.transform = '';
    magnet = tilted = grid = null;
  };

  const flush = () => {
    frame = null;
    const point = pending;
    pending = null;
    if (!point || !point.target.isConnected || !enabled()) { reset(); return; }
    const {target, x, y, touch} = point;
    const spot = target.closest<HTMLElement>('[data-spot]');
    const mag = target.closest<HTMLElement>('[data-mag]');
    const pod = touch ? null : target.closest<HTMLElement>('[data-pod]');

    // Measure each distinct element once before resetting or applying any style.
    const s = spot?.getBoundingClientRect();
    const m = mag === spot ? s : mag?.getBoundingClientRect();
    const p = pod === spot ? s : pod === mag ? m : pod?.getBoundingClientRect();
    if (!touch && !grid?.isConnected) grid = root.getElementById('aGrid');
    const vw = window.innerWidth, vh = window.innerHeight;

    if (magnet && magnet !== mag) magnet.style.transform = '';
    if (tilted && tilted !== pod) tilted.style.transform = '';
    magnet = mag;
    tilted = pod;
    if (spot && s) {
      spot.style.setProperty('--mx', `${x - s.left}px`);
      spot.style.setProperty('--my', `${y - s.top}px`);
    }
    if (mag && m?.width && m.height) {
      const dx = (x - m.left) / m.width - 0.5;
      const dy = (y - m.top) / m.height - 0.5;
      mag.style.transform = `translate(${dx * 6}px, ${dy * 6}px)`;
    }
    if (pod && p?.width && p.height) {
      const dx = (x - p.left) / p.width - 0.5;
      const dy = (y - p.top) / p.height - 0.5;
      pod.style.transform = `perspective(900px) rotateX(${(-dy * 5).toFixed(2)}deg) rotateY(${(dx * 6).toFixed(2)}deg) translateY(-4px)`;
    }
    if (!touch && grid && vw && vh) {
      grid.style.transform = `translate3d(${((0.5 - x / vw) * 22).toFixed(1)}px, ${((0.5 - y / vh) * 22).toFixed(1)}px, 0)`;
    }
  };
  const move = (event: PointerEvent) => {
    if (!enabled() || !(event.target instanceof Element)) return;
    pending = {target: event.target, x: event.clientX, y: event.clientY, touch: event.pointerType === 'touch'};
    if (frame === null) frame = window.requestAnimationFrame(flush);
  };
  const leave = (event: PointerEvent) => {
    const next = event.relatedTarget;
    if (!(next instanceof Element)) { reset(); return; }
    // A move queued just before leaving must not reapply the old interaction.
    if (pending) pending.target = next;
    if (magnet && !magnet.contains(next)) { magnet.style.transform = ''; magnet = null; }
    if (tilted && !tilted.contains(next)) { tilted.style.transform = ''; tilted = null; }
  };
  const sync = () => { if (!enabled()) reset(); };
  const observer = new MutationObserver(sync);
  observer.observe(root.documentElement, {attributes: true, attributeFilter: ['class']});
  reducedMotion?.addEventListener('change', sync);
  root.addEventListener('pointermove', move, {passive: true});
  root.addEventListener('pointerout', leave);
  root.addEventListener('pointercancel', reset);
  return () => {
    root.removeEventListener('pointermove', move);
    root.removeEventListener('pointerout', leave);
    root.removeEventListener('pointercancel', reset);
    reducedMotion?.removeEventListener('change', sync);
    observer.disconnect();
    reset();
  };
}

function bindRipple(root: Document) {
  const ripples = new Set<() => void>();
  const down = (e: PointerEvent) => {
    const el = pointerTarget(e, '[data-ripple]');
    if (!el) return;
    const r = el.getBoundingClientRect();
    const s = document.createElement('span');
    s.className = 'ap-ripple';
    s.style.cssText = `left:${e.clientX - r.left}px;top:${e.clientY - r.top}px`;
    el.appendChild(s);
    // 切换主题/关闭动效可能取消 animationend，不能遗留水波节点。
    const remove = () => {
      window.clearTimeout(fallback);
      s.removeEventListener('animationend', remove);
      ripples.delete(remove);
      s.remove();
    };
    const fallback = window.setTimeout(remove, 700);
    ripples.add(remove);
    s.addEventListener('animationend', remove, {once: true});
  };
  root.addEventListener('pointerdown', down);
  return () => {
    root.removeEventListener('pointerdown', down);
    ripples.forEach(remove => remove());
  };
}

/** ④ 滑动指示器：必须用 getBoundingClientRect 视口坐标差值（offsetTop 跨分组会错位） */
export function movePill(pill: HTMLElement, target: HTMLElement) {
  const parent = pill.parentElement!;
  const p = parent.getBoundingClientRect();
  const t = target.getBoundingClientRect();
  // 视口差值换算到胶囊的定位原点，不重复计入导航边框和 pill 自身的 top。
  const x = t.left - p.left + parent.scrollLeft - parent.clientLeft - pill.offsetLeft;
  const y = t.top - p.top + parent.scrollTop - parent.clientTop - pill.offsetTop;
  pill.style.transform = `translate(${x}px, ${y}px)`;
  pill.style.width = `${t.width}px`;
}

/** ⑤ 数字滚动：requestAnimationFrame + 三次缓出 */
export function countUp(el: HTMLElement, to: number, ms = 900) {
  if (!enabled()) { el.textContent = String(to); return; }
  const from = Number(el.dataset.from ?? 0);
  const t0 = performance.now();
  const step = (now: number) => {
    if (!enabled()) { el.textContent = String(to); return; }
    const k = Math.min(1, (now - t0) / ms);
    const eased = 1 - Math.pow(1 - k, 3);
    el.textContent = String(Math.round(from + (to - from) * eased));
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

export function initAuroraMotion() {
  if (typeof document === 'undefined' || disposeMotion) return disposeMotion;
  reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)');
  const unbindPointer = bindPointerMotion(document);
  const unbindRipple = bindRipple(document);
  const dispose = () => {
    if (disposeMotion !== dispose) return;
    unbindPointer();
    unbindRipple();
    reducedMotion = undefined;
    disposeMotion = undefined;
  };
  disposeMotion = dispose;
  return dispose;
}
