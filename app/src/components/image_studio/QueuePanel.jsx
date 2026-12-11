import React from 'react'

export default function QueuePanel({ queueSnapshot, onControlJob }) {
  const jobs = queueSnapshot?.jobs || []
  return (
    <div className="space-y-2 rounded-lg border border-white/10 bg-white/5 p-3">
      <div className="flex items-center justify-between text-xs text-slate-300">
        <span className="font-semibold uppercase tracking-wider">GPU Queue</span>
        <span>Queued: {queueSnapshot?.queued_count || 0}</span>
      </div>
      {jobs.length === 0 ? (
        <div className="text-xs text-slate-500">No queued media jobs.</div>
      ) : (
        <div className="max-h-40 space-y-1.5 overflow-y-auto">
          {jobs.map((job) => (
            <div
              key={job.id}
              className="flex items-center justify-between rounded border border-white/10 bg-black/40 px-2 py-1.5 text-xs"
            >
              <div className="truncate">
                <span className="font-mono text-cyan-300">{job.id}</span>{' '}
                <span className="text-slate-400">({job.status})</span>
              </div>
              <div className="flex gap-1">
                {job.status === 'queued' && (
                  <button
                    type="button"
                    onClick={() => onControlJob(job.id, 'pause')}
                    className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[11px] text-amber-300"
                  >
                    Pause
                  </button>
                )}
                {job.status === 'paused' && (
                  <button
                    type="button"
                    onClick={() => onControlJob(job.id, 'resume')}
                    className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[11px] text-emerald-300"
                  >
                    Resume
                  </button>
                )}
                {(job.status === 'queued' || job.status === 'paused') && (
                  <button
                    type="button"
                    onClick={() => onControlJob(job.id, 'cancel')}
                    className="rounded bg-rose-500/20 px-1.5 py-0.5 text-[11px] text-rose-300"
                  >
                    Cancel
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
