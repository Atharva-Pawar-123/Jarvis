/**
 * ImageGenView.jsx — JARVIS Image Studio Pro (Modularized Architecture)
 * =====================================================================
 * Local-first creative studio supporting SFW & Mature Mode, configurable
 * batching, persistent GPU queue controls, reference decks, segmentation,
 * and persistent generation history.
 */

import React from 'react'
import { Sparkles, Plus, AlertTriangle, Edit3 } from 'lucide-react'
import useImageStudio from '../hooks/useImageStudio'
import ModeAndBatchControls from './image_studio/ModeAndBatchControls'
import QueuePanel from './image_studio/QueuePanel'
import ReferenceDeck from './image_studio/ReferenceDeck'
import MaskEditorPanel from './image_studio/MaskEditorPanel'
import HistoryGallery from './image_studio/HistoryGallery'

export default function ImageGenView() {
  const studio = useImageStudio()

  const handleSelectModel = (modelId) => {
    studio.setSelectedModel(modelId)
    const found = studio.models.find((m) => m.id === modelId)
    if (found) studio.setLastDisclosures(found)
  }

  const activeSrc = studio.activeImage?.image_base64
    ? studio.activeImage.image_base64.startsWith('data:')
      ? studio.activeImage.image_base64
      : `data:image/png;base64,${studio.activeImage.image_base64}`
    : null

  return (
    <div className="flex h-full w-full flex-col gap-4 overflow-y-auto bg-slate-950 p-4 text-slate-100 md:flex-row">
      {/* Left Sidebar: Sessions, Mode, Batch, Queue, Reference Deck, Masks */}
      <div className="flex w-full shrink-0 flex-col gap-3 md:w-80">
        <div className="flex items-center justify-between rounded-lg border border-white/10 bg-white/5 p-3">
          <div>
            <h2 className="text-sm font-semibold text-white">JARVIS Image Studio</h2>
            <p className="text-[11px] text-slate-400">Local-First Creative Platform</p>
          </div>
          <button
            type="button"
            onClick={studio.createNewSession}
            className="flex items-center gap-1 rounded bg-cyan-600/30 px-2 py-1 text-xs text-cyan-200 hover:bg-cyan-600/50"
          >
            <Plus className="h-3.5 w-3.5" /> New
          </button>
        </div>

        <ModeAndBatchControls
          models={studio.models}
          selectedModel={studio.selectedModel}
          onSelectModel={handleSelectModel}
          contentMode={studio.contentMode}
          onChangeContentMode={studio.changeContentMode}
          batchSize={studio.batchSize}
          onChangeBatchSize={studio.setBatchSize}
          priority={studio.priority}
          onChangePriority={studio.setPriority}
          steps={studio.steps}
          onChangeSteps={studio.setSteps}
          disclosures={studio.lastDisclosures}
        />

        <QueuePanel queueSnapshot={studio.queueSnapshot} onControlJob={studio.controlQueueJob} />

        <ReferenceDeck
          referenceDeck={studio.referenceDeck}
          onAddReference={studio.addReferenceAsset}
          onRemoveReference={studio.removeReferenceAsset}
        />

        <MaskEditorPanel
          maskImage={studio.maskImage}
          maskMode={studio.maskMode}
          onChangeMaskMode={studio.setMaskMode}
          onSegment={studio.runSegmentation}
          onClearMask={() => studio.setMaskImage(null)}
          hasActiveImage={Boolean(activeSrc)}
        />
      </div>

      {/* Main Canvas & Prompt Area */}
      <div className="flex flex-1 flex-col gap-3">
        {studio.errorMessage && (
          <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/50 p-3 text-xs text-rose-200">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <div className="flex-1">{studio.errorMessage}</div>
            <button
              type="button"
              onClick={() => studio.setErrorMessage('')}
              className="text-rose-300 hover:text-white"
            >
              ×
            </button>
          </div>
        )}

        <div className="flex min-h-[340px] flex-1 items-center justify-center rounded-xl border border-white/10 bg-black/40 p-4">
          {activeSrc ? (
            <img
              src={activeSrc}
              alt={studio.activeImage?.prompt || 'Generated output'}
              className="max-h-[520px] rounded-lg object-contain shadow-lg"
            />
          ) : (
            <div className="text-center text-sm text-slate-500">
              Enter a prompt below to generate locally with SD WebUI Forge.
            </div>
          )}
        </div>

        <div className="space-y-2 rounded-xl border border-white/10 bg-white/5 p-3">
          <textarea
            rows={3}
            value={studio.prompt}
            onChange={(e) => studio.setPrompt(e.target.value)}
            placeholder="Describe your creative vision..."
            className="w-full rounded-lg border border-white/10 bg-black/50 p-2.5 text-sm text-white placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
          />
          <input
            type="text"
            value={studio.negativePrompt}
            onChange={(e) => studio.setNegativePrompt(e.target.value)}
            placeholder="Optional negative prompt..."
            className="w-full rounded-lg border border-white/10 bg-black/40 px-2.5 py-1.5 text-xs text-white placeholder-slate-500"
          />
          <div className="flex flex-wrap items-center justify-end gap-2">
            {activeSrc && (
              <button
                type="button"
                disabled={studio.isGenerating}
                onClick={studio.editActiveImage}
                className="flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/10 px-4 py-2 text-xs font-medium text-white hover:bg-white/20 disabled:opacity-50"
              >
                <Edit3 className="h-3.5 w-3.5" /> Edit Active
              </button>
            )}
            <button
              type="button"
              disabled={studio.isGenerating || !studio.prompt.trim()}
              onClick={studio.generate}
              className="flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-2 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              {studio.isGenerating ? 'Generating...' : `Generate (${studio.batchSize})`}
            </button>
          </div>
        </div>

        <HistoryGallery
          assets={studio.libraryAssets.length ? studio.libraryAssets : studio.assets}
          onSelectAsset={(asset) => studio.setActiveImage(asset)}
        />
      </div>
    </div>
  )
}
