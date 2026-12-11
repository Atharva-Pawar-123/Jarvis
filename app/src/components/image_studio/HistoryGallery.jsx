import React from 'react'

export default function HistoryGallery({ assets, onSelectAsset }) {
  return (
    <div className="space-y-2 rounded-lg border border-white/10 bg-white/5 p-3">
      <div className="text-xs font-semibold uppercase tracking-wider text-slate-300">
        Persistent History ({assets.length})
      </div>
      <div className="grid max-h-48 grid-cols-3 gap-2 overflow-y-auto">
        {assets.map((asset, idx) => {
          const src = asset.image_base64
            ? asset.image_base64.startsWith('data:')
              ? asset.image_base64
              : `data:image/png;base64,${asset.image_base64}`
            : ''
          if (!src) return null
          return (
            <button
              key={asset.id || idx}
              type="button"
              onClick={() => onSelectAsset(asset)}
              className="overflow-hidden rounded border border-white/10 bg-black/40 hover:border-cyan-400"
            >
              <img src={src} alt={asset.prompt || 'History asset'} className="h-16 w-full object-cover" />
            </button>
          )
        })}
      </div>
    </div>
  )
}
