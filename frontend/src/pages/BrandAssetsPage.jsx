import React from 'react';

export function BrandAssetsPage() {
  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Title */}
      <div className="flex flex-col space-y-1 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs">
        <h1 className="text-2xl lg:text-3xl font-extrabold text-on-surface tracking-tight">
          AI Managed Services Console Logo & Brand Assets
        </h1>
        <p className="text-sm font-normal text-on-surface-variant">
          Official brand icon vector assets, dark/light variants, and usage guidelines for NexusOps console integrations.
        </p>
      </div>

      {/* Asset Showcase */}
      <div className="bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs space-y-6">
        <div className="flex flex-col sm:flex-row items-center gap-6 p-6 bg-primary rounded-xl text-on-primary shadow-xs">
          <div className="w-16 h-16 rounded-xl bg-gradient-to-tr from-secondary to-primary p-3 flex items-center justify-center text-on-primary shadow-md shrink-0">
            <span className="material-symbols-outlined text-4xl">smart_toy</span>
          </div>

          <div className="space-y-1 text-center sm:text-left">
            <h2 className="text-lg font-bold text-on-primary">NexusOps AI Console Primary Mark</h2>
            <p className="font-mono text-xs text-on-primary/80">Dimensions: 36px × 36px Vector SVG</p>
            <p className="font-mono text-xs text-secondary-fixed font-bold">MimeType: image/svg+xml</p>
          </div>
        </div>

        {/* Technical Guidelines */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 font-mono text-xs">
          <div className="p-4 bg-surface-container-low rounded-lg border border-outline-variant/20 space-y-2">
            <span className="text-on-surface-variant font-extrabold uppercase text-[10px] block">Primary Hex Code</span>
            <div className="flex items-center gap-2">
              <div className="w-5 h-5 rounded bg-primary border border-outline-variant/30"></div>
              <strong className="text-on-surface font-bold text-sm">#0F172A (Primary Chrome)</strong>
            </div>
          </div>

          <div className="p-4 bg-surface-container-low rounded-lg border border-outline-variant/20 space-y-2">
            <span className="text-on-surface-variant font-extrabold uppercase text-[10px] block">Secondary Accent</span>
            <div className="flex items-center gap-2">
              <div className="w-5 h-5 rounded bg-secondary border border-outline-variant/30"></div>
              <strong className="text-secondary font-bold text-sm">#6366F1 (Brand Accent)</strong>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

