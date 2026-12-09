'use client';

export function PixelComfyUIIcon({size = 22, className = ''}: {size?: number; className?: string}) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" shapeRendering="crispEdges" aria-hidden="true" className={className}>
      {/* ComfyUI pixel node-graph emblem */}
      <rect x="1" y="2" width="6" height="4" fill="var(--color-accent)"/>
      <rect x="2" y="3" width="4" height="2" fill="var(--color-bg-base)"/>
      <rect x="7" y="4" width="2" height="1" fill="var(--color-primary)"/>
      <rect x="8" y="4" width="1" height="4" fill="var(--color-primary)"/>
      <rect x="9" y="7" width="6" height="4" fill="var(--color-primary)"/>
      <rect x="10" y="8" width="4" height="2" fill="var(--color-bg-base)"/>
      <rect x="2" y="10" width="6" height="4" fill="var(--color-accent)"/>
      <rect x="3" y="11" width="4" height="2" fill="var(--color-bg-base)"/>
      <rect x="8" y="11" width="2" height="1" fill="var(--color-primary)"/>
      <rect x="9" y="10" width="1" height="2" fill="var(--color-primary)"/>
    </svg>
  );
}

export function PixelClapperboard({size = 20, className = ''}: {size?: number; className?: string}) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" shapeRendering="crispEdges" aria-hidden="true" className={className}>
      <rect x="1" y="2" width="14" height="3" fill="var(--color-primary)"/>
      <rect x="3" y="2" width="2" height="3" fill="var(--color-bg-surface)"/>
      <rect x="7" y="2" width="2" height="3" fill="var(--color-bg-surface)"/>
      <rect x="11" y="2" width="2" height="3" fill="var(--color-bg-surface)"/>
      <rect x="1" y="6" width="14" height="8" fill="var(--color-border-default)"/>
      <rect x="2" y="7" width="12" height="6" fill="var(--color-bg-inset)"/>
      <rect x="6" y="8" width="2" height="4" fill="var(--color-primary)"/>
      <rect x="8" y="9" width="2" height="2" fill="var(--color-primary)"/>
    </svg>
  );
}

export function PixelCatSprite({size = 64, className = ''}: {size?: number; className?: string}) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" shapeRendering="crispEdges" aria-hidden="true" className={'px-cat-bob ' + className}>
      <rect x="3" y="2" width="2" height="3" fill="var(--color-primary)"/>
      <rect x="11" y="2" width="2" height="3" fill="var(--color-primary)"/>
      <rect x="4" y="3" width="1" height="1" fill="var(--color-status-failed-fg)"/>
      <rect x="11" y="3" width="1" height="1" fill="var(--color-status-failed-fg)"/>
      <rect x="3" y="4" width="10" height="8" fill="var(--color-primary)"/>
      <rect x="2" y="5" width="12" height="6" fill="var(--color-primary)"/>
      <rect x="5" y="7" width="2" height="2" fill="var(--color-bg-base)"/>
      <rect x="9" y="7" width="2" height="2" fill="var(--color-bg-base)"/>
      <rect x="5" y="7" width="1" height="1" fill="var(--color-accent)"/>
      <rect x="9" y="7" width="1" height="1" fill="var(--color-accent)"/>
      <rect x="7" y="9" width="2" height="1" fill="var(--color-status-failed-fg)"/>
      <rect x="4" y="12" width="8" height="2" fill="var(--color-border-default)"/>
    </svg>
  );
}

export function PixelCartridgeArt({variant, isMusic = false}: {variant: number; isMusic?: boolean}) {
  if (isMusic) {
    return (
      <svg viewBox="0 0 64 36" preserveAspectRatio="xMidYMid slice" shapeRendering="crispEdges" aria-hidden="true" className="h-full w-full">
        <rect width="64" height="36" fill="var(--color-bg-inset)"/>
        <rect x="21" y="5" width="22" height="26" fill="var(--color-bg-surface)"/>
        <rect x="23" y="7" width="18" height="22" fill="var(--color-bg-elevated)"/>
        <rect x="28" y="14" width="8" height="8" fill="var(--color-accent)"/>
        <rect x="31" y="17" width="2" height="2" fill="var(--color-bg-base)"/>
        <rect x="7" y="24" width="3" height="8" fill="var(--color-accent)"/>
        <rect x="12" y="18" width="3" height="14" fill="var(--color-status-completed-fg)"/>
        <rect x="49" y="20" width="3" height="12" fill="var(--color-primary)"/>
        <rect x="54" y="14" width="3" height="18" fill="var(--color-accent)"/>
      </svg>
    );
  }
  const index = Math.abs(variant) % 3;
  if (index === 0) {
    return (
      <svg viewBox="0 0 64 36" preserveAspectRatio="xMidYMid slice" shapeRendering="crispEdges" aria-hidden="true" className="h-full w-full">
        <rect width="64" height="36" fill="var(--color-bg-inset)"/>
        <rect x="47" y="5" width="7" height="7" fill="var(--color-primary)"/>
        <rect x="48" y="6" width="5" height="5" fill="var(--color-primary-hover)"/>
        <polygon points="0,36 16,16 32,36" fill="var(--color-bg-surface)"/>
        <polygon points="20,36 40,12 64,36" fill="var(--color-bg-elevated)"/>
        <rect x="0" y="29" width="64" height="7" fill="var(--color-border-default)"/>
        <rect x="26" y="21" width="10" height="8" fill="var(--color-bg-base)"/>
        <rect x="24" y="19" width="14" height="2" fill="var(--color-status-failed-fg)"/>
        <rect x="29" y="24" width="3" height="3" fill="var(--color-primary)"/>
      </svg>
    );
  }
  if (index === 1) {
    return (
      <svg viewBox="0 0 64 36" preserveAspectRatio="xMidYMid slice" shapeRendering="crispEdges" aria-hidden="true" className="h-full w-full">
        <rect width="64" height="36" fill="var(--color-bg-base)"/>
        <rect x="10" y="6" width="10" height="10" fill="var(--color-status-failed-fg)"/>
        <rect x="12" y="8" width="6" height="6" fill="var(--color-primary)"/>
        <rect x="0" y="24" width="64" height="12" fill="var(--color-bg-surface)"/>
        <rect x="0" y="29" width="64" height="7" fill="var(--color-bg-inset)"/>
        <rect x="40" y="13" width="2" height="16" fill="var(--color-text-primary)"/>
        <rect x="42" y="14" width="9" height="5" fill="var(--color-primary)"/>
        <rect x="44" y="16" width="5" height="2" fill="var(--color-status-failed-fg)"/>
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 64 36" preserveAspectRatio="xMidYMid slice" shapeRendering="crispEdges" aria-hidden="true" className="h-full w-full">
      <rect width="64" height="36" fill="var(--color-bg-inset)"/>
      <rect x="0" y="26" width="64" height="10" fill="var(--color-bg-surface)"/>
      <rect x="18" y="14" width="28" height="14" fill="var(--color-bg-elevated)"/>
      <rect x="15" y="12" width="34" height="3" fill="var(--color-border-default)"/>
      <rect x="22" y="18" width="6" height="6" fill="var(--color-primary)"/>
      <rect x="36" y="18" width="6" height="6" fill="var(--color-accent)"/>
      <rect x="9" y="8" width="1" height="4" fill="var(--color-accent)"/>
      <rect x="52" y="6" width="1" height="5" fill="var(--color-accent)"/>
    </svg>
  );
}
