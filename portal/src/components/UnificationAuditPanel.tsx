import { isAxiosError } from 'axios'
import { useState } from 'react'

import { userFacingApiError } from '../api/errors'
import { type PipelineStage, pipelineStart } from '../api/pipeline'
import { useToast } from '../context/ToastContext'

type UnificationAuditPanelProps = { disabled?: boolean }

const STAGE_LABELS: Record<PipelineStage, string> = { unification: 'Unification', auditing: 'Audit' }

export function UnificationAuditPanel({ disabled = false }: UnificationAuditPanelProps) {
  const { pushToast } = useToast()
  const [starting, setStarting] = useState<Record<PipelineStage, boolean>>({ unification: false, auditing: false })
  const [lastRun, setLastRun] = useState<Partial<Record<PipelineStage, string>>>({})

  async function handleStart(stage: PipelineStage) {
    if (disabled || starting[stage]) return
    setStarting(prev => ({ ...prev, [stage]: true }))
    try {
      const result = await pipelineStart(stage)
      setLastRun(prev => ({ ...prev, [stage]: result.execution_id }))
      pushToast({ kind: 'success', message: `${STAGE_LABELS[stage]} started.` })
    } catch (err) {
      if (isAxiosError(err) && err.response?.status === 429) {
        pushToast({
          kind: 'error',
          message:
            err.response.data?.error === 'PIPELINE_BUSY_ERR' ?
              `The previous ${STAGE_LABELS[stage].toLowerCase()} run has not finished yet.`
            : userFacingApiError(err, 'Too many requests. Try again later.'),
        })
        return
      }
      const message = userFacingApiError(err, `Could not start ${STAGE_LABELS[stage].toLowerCase()}.`)
      pushToast({
        kind: 'error',
        message: `${message} If the request reached the server, the job may still have started.`,
      })
    } finally {
      setStarting(prev => ({ ...prev, [stage]: false }))
    }
  }

  const isProd = __ENV_CONFIG_BACKEND__.APP_ENV === 'prod'

  return (
    <section className='mt-6 rounded-xl border border-slate-200 bg-white p-6' aria-labelledby='pipeline-heading'>
      <h2 className='text-lg font-semibold text-slate-900' id='pipeline-heading'>
        Unification &amp; Audit
      </h2>
      <p className='mt-2 text-sm text-slate-500' id='pipeline-hint'>
        Trigger unification or auditing independently on current shared data.
      </p>
      {!isProd && (
        <p
          className='mt-3 rounded-md border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-sm font-medium text-amber-900'
          role='alert'
        >
          Warning: You are not in prod, but these buttons trigger the production pipeline jobs. Use with caution.
        </p>
      )}
      <div className='mt-4 flex flex-wrap gap-3'>
        {(['unification', 'auditing'] as const).map(stage => (
          <button
            key={stage}
            className='cursor-pointer rounded-md bg-blue-600 px-5 py-2.5 font-semibold text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-wait disabled:opacity-60'
            type='button'
            aria-describedby='pipeline-hint'
            disabled={disabled || starting[stage]}
            onClick={() => handleStart(stage)}
          >
            {starting[stage] ? `Starting ${STAGE_LABELS[stage]}…` : `Run ${STAGE_LABELS[stage]}`}
          </button>
        ))}
      </div>
      {(lastRun.unification || lastRun.auditing) && (
        <div className='mt-4 space-y-1 text-sm wrap-anywhere text-slate-500'>
          {lastRun.unification && <p>Unification Run ID: {lastRun.unification}</p>}
          {lastRun.auditing && <p>Audit Run ID: {lastRun.auditing}</p>}
        </div>
      )}
    </section>
  )
}
