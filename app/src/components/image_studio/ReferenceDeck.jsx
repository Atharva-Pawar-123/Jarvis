import React, { useState } from 'react'

export default function ReferenceDeck({ referenceDeck, onAddReference, onRemoveReference }) {
  const [role, setRole] = useState('style')

  const handleFileChange = (e) => {
    const file = e.target.files?.[0]
    if (file) onAddReference(file, role)
    e.target.value = ''
  }

  return (
    <div className="space-y-2 rounded-lg border border-white/10 bg-white/5 p-3">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
          Reference Deck ({referenceDeck.length}/5)
        </span>
        <select
          value={role}
          onChange={(e) => setRole(e.target.value)}
          className="rounded border border-white/10 bg-black/50 px-1.5 py-0.5 text-xs text-white"
        >
          <option value="style">Style (IP-Adapter)</option>
          <option value="pose">Pose (OpenPose)</option>
          <option value="depth">Depth</option>
          <option value="canny">Canny</option>
          <option value="ip2p">IP2P</option>
        </select>
      </div>
      <input
        type="file"
        accept="image/*"
        onChange={handleFileChange}
        className="block w-full text-xs text-slate-400"
      />
      <div className="grid grid-cols-3 gap-2">
        {referenceDeck.map((ref, idx) => (
          <div key={ref.id || idx} className="relative rounded border border-white/10 bg-black/40 p-1">
            <img
              src={
                ref.image_base64?.startsWith('data:')
                  ? ref.image_base64
                  : `data:image/png;base64,${ref.image_base64}`
              }
              alt={`Ref ${idx + 1}`}
              className="h-14 w-full rounded object-cover"
            />
            <div className="mt-1 flex items-center justify-between text-[10px] text-slate-300">
              <span>{ref.role}</span>
              <button
                type="button"
                onClick={() => onRemoveReference(idx)}
                className="text-rose-400 hover:text-rose-300"
              >
                ×
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
