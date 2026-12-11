import React from 'react'

export default function ModeAndBatchControls({
  models,
  selectedModel,
  onSelectModel,
  contentMode,
  onChangeContentMode,
  batchSize,
  onChangeBatchSize,
  priority,
  onChangePriority,
  steps,
  onChangeSteps,
  disclosures,
}) {
  return (
    <div className="space-y-3 rounded-lg border border-white/10 bg-white/5 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
          Creative Mode
        </span>
        <div className="flex rounded-md border border-white/10 bg-black/40 p-0.5">
          <button
            type="button"
            onClick={() => onChangeContentMode('sfw')}
            className={`rounded px-2.5 py-1 text-xs font-medium ${
              contentMode === 'sfw' ? 'bg-cyan-500/20 text-cyan-300' : 'text-slate-400'
            }`}
          >
            SFW
          </button>
          <button
            type="button"
            onClick={() => onChangeContentMode('mature')}
            className={`rounded px-2.5 py-1 text-xs font-medium ${
              contentMode === 'mature' ? 'bg-amber-500/20 text-amber-300' : 'text-slate-400'
            }`}
          >
            Mature Mode (Adult NSFW)
          </button>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-2">
        <label className="text-xs text-slate-400">
          Batch
          <input
            type="number"
            min={1}
            value={batchSize}
            onChange={(e) => onChangeBatchSize(Math.max(1, Number(e.target.value) || 1))}
            className="mt-1 w-full rounded border border-white/10 bg-black/40 px-2 py-1 text-xs text-white"
          />
        </label>
        <label className="text-xs text-slate-400">
          Priority
          <input
            type="number"
            value={priority}
            onChange={(e) => onChangePriority(Number(e.target.value) || 0)}
            className="mt-1 w-full rounded border border-white/10 bg-black/40 px-2 py-1 text-xs text-white"
          />
        </label>
        <label className="text-xs text-slate-400">
          Steps
          <input
            type="number"
            min={1}
            max={100}
            value={steps}
            onChange={(e) => onChangeSteps(Math.max(1, Number(e.target.value) || 20))}
            className="mt-1 w-full rounded border border-white/10 bg-black/40 px-2 py-1 text-xs text-white"
          />
        </label>
      </div>

      <label className="block text-xs text-slate-400">
        Local Checkpoint
        <select
          value={selectedModel}
          onChange={(e) => onSelectModel(e.target.value)}
          className="mt-1 w-full rounded border border-white/10 bg-black/50 px-2 py-1.5 text-xs text-white"
        >
          {models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </select>
      </label>

      {disclosures && (
        <div className="rounded border border-white/10 bg-black/30 p-2 text-[11px] text-slate-300">
          <div>
            <span className="font-semibold text-cyan-300">License:</span> {disclosures.license}
          </div>
          {Array.isArray(disclosures.limitations) && disclosures.limitations.length > 0 && (
            <div className="mt-1 text-slate-400">{disclosures.limitations[0]}</div>
          )}
        </div>
      )}
    </div>
  )
}
