import { isAxiosError } from 'axios'
import { useEffect, useRef, useState } from 'react'

import { userFacingApiError } from '../api/errors'
import { isPipelineRunning, type PipelineExecution, pipelineStart, pipelineStatusQuery } from '../api/pipeline'
import { useToast } from '../context/ToastContext'

type UnificationAuditPanelProps = {
  uploading: boolean
  startingPipeline: boolean
  setStartingPipeline: (starting: boolean) => void
  execution: PipelineExecution | null
  setExecution: (execution: PipelineExecution) => void
}

export function UnificationAuditPanel({
  uploading,
  startingPipeline,
  setStartingPipeline,
  execution,
  setExecution,
}: UnificationAuditPanelProps) {
  const { pushToast } = useToast()
  const pipelineStartPending = useRef(false)
  const [pollingPaused, setPollingPaused] = useState(false)
  const pipelineRunning = isPipelineRunning(execution)
  const executionId = execution?.execution_id

  useEffect(() => {
    if (!executionId || !pipelineRunning || pollingPaused) return
    const runId = executionId
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>

    async function poll() {
      try {
        const next = await pipelineStatusQuery(runId, controller.signal)
        if (controller.signal.aborted) return
        setExecution(next)
      } catch (err) {
        if (controller.signal.aborted) return
        pushToast({
          kind: 'error',
          message: userFacingApiError(err, 'Could not check pipeline status. Status checks will retry automatically.'),
        })
        if (isAxiosError(err) && [401, 403, 404].includes(err.response?.status ?? 0)) {
          setPollingPaused(true)
          return
        }
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 10_000)
    }

    timer = setTimeout(poll, 10_000)
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [executionId, pipelineRunning, pollingPaused, setExecution, pushToast])

  async function handleStartPipeline() {
    if (pipelineStartPending.current || pipelineRunning || uploading) return
    pipelineStartPending.current = true
    setStartingPipeline(true)
    setPollingPaused(false)
    try {
      setExecution(await pipelineStart())
    } catch (err) {
      if (isAxiosError(err) && err.response?.status === 429) {
        pushToast({
          kind: 'error',
          message:
            err.response.data?.error === 'PIPELINE_BUSY_ERR' ?
              'A pipeline run is already in progress. Wait for it to finish before starting another run.'
            : userFacingApiError(err, 'Too many requests. Try again later.'),
        })
        return
      }
      const message = userFacingApiError(err, 'Could not start the pipeline.')
      pushToast({
        kind: 'error',
        message: `${message} If the request reached the server, the pipeline may still have started. Check execution history before retrying.`,
      })
    } finally {
      if (pipelineStartPending.current) pipelineStartPending.current = false
      setStartingPipeline(false)
    }
  }

  return (
    <section className='mt-6 rounded-xl border border-slate-200 bg-white p-6' aria-labelledby='pipeline-heading'>
      <h2 className='text-lg font-semibold text-slate-900' id='pipeline-heading'>
        Unification &amp; Audit
      </h2>
      <p className='mt-2 text-sm text-slate-500' id='pipeline-hint'>
        Process all current shared data. Audit starts automatically after unification succeeds.
      </p>
      <button
        className='mt-4 cursor-pointer rounded-md bg-blue-600 px-5 py-2.5 font-semibold text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-wait disabled:opacity-60'
        type='button'
        aria-describedby='pipeline-hint'
        disabled={uploading || startingPipeline || pipelineRunning}
        onClick={handleStartPipeline}
      >
        {startingPipeline ?
          'Starting…'
        : pipelineRunning ?
          'Pipeline running…'
        : 'Run Unification & Audit'}
      </button>
      <div className='mt-4' role='status'>
        {execution && (
          <p
            className={
              execution.state === 'FAILED' ? 'text-red-700'
              : execution.state === 'SUCCEEDED' ?
                'text-emerald-800'
              : 'text-slate-700'
            }
          >
            {execution.state}
            {execution.state === 'ACTIVE' && execution.stage && ` Current step: ${execution.stage}.`}
          </p>
        )}
      </div>
      {execution && <p className='mt-1 text-sm wrap-anywhere text-slate-500'>Run ID: {execution.execution_id}</p>}
      {pollingPaused && (
        <button
          className='mt-3 cursor-pointer text-blue-700 underline'
          type='button'
          onClick={() => setPollingPaused(false)}
        >
          Resume status checks
        </button>
      )}
    </section>
  )
}
