import { useState, useEffect, useCallback } from 'react'
import imageStudioService from '../services/imageStudioService'

export function useImageStudio() {
  const [models, setModels] = useState([])
  const [selectedModel, setSelectedModel] = useState('')
  const [sessions, setSessions] = useState([])
  const [activeSessionId, setActiveSessionId] = useState(null)
  const [assets, setAssets] = useState([])
  const [libraryAssets, setLibraryAssets] = useState([])
  const [queueSnapshot, setQueueSnapshot] = useState({ jobs: [], queued_count: 0, active_job_id: null })

  const [prompt, setPrompt] = useState('')
  const [negativePrompt, setNegativePrompt] = useState('')
  const [contentMode, setContentMode] = useState('sfw')
  const [batchSize, setBatchSize] = useState(1)
  const [priority, setPriority] = useState(0)
  const [steps, setSteps] = useState(20)
  const [width, setWidth] = useState(512)
  const [height, setHeight] = useState(512)
  const [denoisingStrength, setDenoisingStrength] = useState(0.65)

  const [referenceDeck, setReferenceDeck] = useState([]) // [{ id, role, weight, image_base64 }]
  const [maskImage, setMaskImage] = useState(null)
  const [maskMode, setMaskMode] = useState('foreground')
  const [activeImage, setActiveImage] = useState(null)

  const [isGenerating, setIsGenerating] = useState(false)
  const [errorMessage, setErrorMessage] = useState('')
  const [lastDisclosures, setLastDisclosures] = useState(null)

  const refreshQueue = useCallback(async () => {
    try {
      const snap = await imageStudioService.getQueue()
      setQueueSnapshot(snap)
    } catch {
      // ignore transient polling errors
    }
  }, [])

  const loadLibrary = useCallback(async () => {
    try {
      const data = await imageStudioService.listLibrary({ limit: 60 })
      setLibraryAssets(data.assets || [])
    } catch {
      // ignore
    }
  }, [])

  const loadSession = useCallback(async (sid) => {
    if (!sid) return
    try {
      const sess = await imageStudioService.getSession(sid)
      setActiveSessionId(sid)
      setAssets(sess.assets || [])
      if (sess.workspace_state) {
        const ws = typeof sess.workspace_state === 'string'
          ? JSON.parse(sess.workspace_state || '{}')
          : sess.workspace_state
        if (ws.content_mode) setContentMode(ws.content_mode)
        if (ws.selectedModel) setSelectedModel(ws.selectedModel)
        if (Array.isArray(ws.reference_deck)) setReferenceDeck(ws.reference_deck)
        if (ws.mask_image) setMaskImage(ws.mask_image)
      }
    } catch (e) {
      setErrorMessage(e.message)
    }
  }, [])

  useEffect(() => {
    let mounted = true
    async function init() {
      try {
        const [mRes, sRes] = await Promise.all([
          imageStudioService.listModels(),
          imageStudioService.listSessions(),
        ])
        if (!mounted) return
        const loadedModels = mRes.models || []
        setModels(loadedModels)
        if (loadedModels.length && !selectedModel) {
          setSelectedModel(loadedModels[0].id)
          setLastDisclosures(loadedModels[0])
        }
        const loadedSessions = sRes.sessions || []
        setSessions(loadedSessions)
        if (loadedSessions.length) {
          loadSession(loadedSessions[0].session_id)
        }
      } catch (e) {
        if (mounted) setErrorMessage(e.message)
      }
      refreshQueue()
      loadLibrary()
    }
    init()
    const timer = setInterval(refreshQueue, 3000)
    return () => {
      mounted = false
      clearInterval(timer)
    }
  }, [loadLibrary, loadSession, refreshQueue])

  const changeContentMode = async (nextMode) => {
    setContentMode(nextMode)
    if (activeSessionId) {
      try {
        await imageStudioService.updateSessionState(activeSessionId, { content_mode: nextMode })
      } catch {
        // ignore
      }
    }
  }

  const createNewSession = async () => {
    try {
      const sess = await imageStudioService.createSession({ title: 'Visual Session', mode: 'generate' })
      setSessions((prev) => [sess, ...prev])
      setActiveSessionId(sess.session_id)
      setAssets([])
      setReferenceDeck([])
      setMaskImage(null)
    } catch (e) {
      setErrorMessage(e.message)
    }
  }

  const generate = async () => {
    if (!prompt.trim()) return
    setIsGenerating(true)
    setErrorMessage('')
    try {
      const res = await imageStudioService.generateImage({
        prompt,
        negative_prompt: negativePrompt,
        model: selectedModel || 'auto',
        steps,
        width,
        height,
        session_id: activeSessionId,
        batch_size: batchSize,
        priority,
        content_mode: contentMode,
      })
      if (res.disclosures) setLastDisclosures(res.disclosures)
      if (res.images?.length) {
        const first = res.images[0]
        setActiveImage({ id: first.id, image_base64: first.image_base64, prompt })
        setAssets((prev) => [...prev, ...res.images])
      } else if (res.image_base64) {
        setActiveImage({ id: res.id, image_base64: res.image_base64, prompt })
      }
      refreshQueue()
      loadLibrary()
    } catch (e) {
      setErrorMessage(e.message)
    } finally {
      setIsGenerating(false)
    }
  }

  const editActiveImage = async () => {
    if (!activeImage?.image_base64 || !prompt.trim()) return
    setIsGenerating(true)
    setErrorMessage('')
    try {
      const refs = referenceDeck.map((r) => ({ image: r.image_base64, role: r.role, weight: r.weight }))
      const res = await imageStudioService.editImage({
        init_image: activeImage.image_base64,
        prompt,
        negative_prompt: negativePrompt,
        mask_image: maskImage,
        model: selectedModel || 'auto',
        denoising_strength: denoisingStrength,
        steps,
        session_id: activeSessionId,
        parent_asset_id: activeImage.id || null,
        reference_images: refs.length ? refs : null,
        priority,
        content_mode: contentMode,
      })
      if (res.disclosures) setLastDisclosures(res.disclosures)
      setActiveImage({ id: res.id, image_base64: res.image_base64, prompt })
      refreshQueue()
      loadLibrary()
    } catch (e) {
      setErrorMessage(e.message)
    } finally {
      setIsGenerating(false)
    }
  }

  const runSegmentation = async () => {
    if (!activeImage?.image_base64) return
    setErrorMessage('')
    try {
      const res = await imageStudioService.segmentImage({
        image: activeImage.image_base64,
        mask_mode: maskMode,
      })
      if (res.mask_base64) {
        const dataUri = `data:image/png;base64,${res.mask_base64}`
        setMaskImage(dataUri)
        if (activeSessionId) {
          await imageStudioService.updateSessionState(activeSessionId, { mask_image: dataUri })
        }
      }
    } catch (e) {
      setErrorMessage(e.message)
    }
  }

  const addReferenceAsset = async (file, role = 'style') => {
    try {
      const uploaded = await imageStudioService.uploadImage(file, activeSessionId)
      const nextDeck = [
        ...referenceDeck.slice(0, 4),
        { id: uploaded.id, role, weight: 0.8, image_base64: uploaded.image_base64 },
      ]
      setReferenceDeck(nextDeck)
      if (activeSessionId) {
        await imageStudioService.updateSessionState(activeSessionId, { reference_deck: nextDeck })
      }
    } catch (e) {
      setErrorMessage(e.message)
    }
  }

  const removeReferenceAsset = async (idx) => {
    const nextDeck = referenceDeck.filter((_, i) => i !== idx)
    setReferenceDeck(nextDeck)
    if (activeSessionId) {
      await imageStudioService.updateSessionState(activeSessionId, { reference_deck: nextDeck }).catch(() => {})
    }
  }

  const controlQueueJob = async (jobId, action) => {
    try {
      if (action === 'cancel') await imageStudioService.cancelJob(jobId)
      if (action === 'pause') await imageStudioService.pauseJob(jobId)
      if (action === 'resume') await imageStudioService.resumeJob(jobId)
      refreshQueue()
    } catch (e) {
      setErrorMessage(e.message)
    }
  }

  return {
    models,
    selectedModel,
    setSelectedModel,
    sessions,
    activeSessionId,
    loadSession,
    createNewSession,
    assets,
    libraryAssets,
    queueSnapshot,
    prompt,
    setPrompt,
    negativePrompt,
    setNegativePrompt,
    contentMode,
    changeContentMode,
    batchSize,
    setBatchSize,
    priority,
    setPriority,
    steps,
    setSteps,
    width,
    setWidth,
    height,
    setHeight,
    denoisingStrength,
    setDenoisingStrength,
    referenceDeck,
    addReferenceAsset,
    removeReferenceAsset,
    maskImage,
    setMaskImage,
    maskMode,
    setMaskMode,
    activeImage,
    setActiveImage,
    isGenerating,
    errorMessage,
    setErrorMessage,
    lastDisclosures,
    setLastDisclosures,
    generate,
    editActiveImage,
    runSegmentation,
    controlQueueJob,
    loadLibrary,
  }
}

export default useImageStudio
