"use client";

interface LumenXBrandingProps {
  size?: "sm" | "md";
  showSlogan?: boolean;
}

export default function LumenXBranding({ size = "md", showSlogan = true }: LumenXBrandingProps) {
  const logoSize = size === "sm" ? "w-9 h-9" : "w-14 h-14";
  const titleSize = size === "sm" ? "text-lg" : "text-xl";

  return (
    <div aria-label="AtelierOS">
      <div className="flex gap-3 items-center">
        <div className={`${logoSize} flex-shrink-0 flex items-center justify-center rounded-xl bg-primary/10 text-primary`}>
          <svg width={size === "sm" ? 22 : 30} height={size === "sm" ? 22 : 30} viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M12 3.5L4.5 20.5H8.1L12 11.2L15.9 20.5H19.5L12 3.5Z" fill="currentColor" />
            <path d="M9.2 15.2H14.8L13.7 17.8H10.3L9.2 15.2Z" fill="#38BDF8" />
          </svg>
        </div>
        <div className="flex flex-col justify-center">
          <div className="flex items-baseline leading-tight">
            <span className={`font-mono ${titleSize} font-bold tracking-tight text-foreground`}>
              Atelier
            </span>
            <span className={`font-mono ${titleSize} font-black tracking-tight text-primary`}>
              OS
            </span>
          </div>
          {size !== "sm" && (
            <span className="font-mono text-[0.6875rem] text-text-muted tracking-[0.2em] uppercase -mt-0.5">
              工坊台 · AI 创作宿主机
            </span>
          )}
        </div>
      </div>
      {showSlogan && (
        <p className="font-mono atelier-display text-[0.5rem] text-text-muted tracking-[0.15em] text-center mt-2.5 uppercase">
          LOCAL AI CREATIVE STUDIO HOST
        </p>
      )}
    </div>
  );
}
