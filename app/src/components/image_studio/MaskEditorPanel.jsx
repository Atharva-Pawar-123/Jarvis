import React from 'react'

export default function MaskEditorPanel({
  maskImage,
  maskMode,
  onChangeMaskMode,
  onSegment,
  onClearMask,
  hasActiveImage,
}) {
  return (
    <div className="space-y-2 rounded-lg border border-white/10 bg-white/5 p-3">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
          Mask &amp; Segmentation
        </span>
        <select
          value={maskMode}
          onChange={(e) => onChangeMaskMode(e.target.value)}
          className="rounded border border-white/10 bg-black/50 px-1.5 py-0.5 text-xs text-white"
        >
          <option value="foreground">Foreground Subject</option>
          <option value="background">Background</option>
          <option value="raw">Full Class Map</option>
        </select>
      </div>
      <div className="flex gap-2">
        <button
          type="button"
          disabled={!hasActiveImage}
          onClick={onSegment}
          className="flex-1 rounded bg-cyan-600/30 px-2 py-1 text-xs font-medium text-cyan-200 disabled:opacity-40"
        >
          Auto-Segment Mask
        </button>
        {maskImage && (
          <button
            type="button"
            onClick={onClearMask}
            className="rounded bg-rose-500/20 px-2 py-1 text-xs text-rose-300"
          >
            Clear
          </button>
        )}
      </div>
      {maskImage && (
        <img
          src={maskImage}
          alt="Active segmentation mask"
          className="h-20 w-full rounded border border-white/10 object-contain bg-black/50"
        />
      )}
    </div>
  )
}
