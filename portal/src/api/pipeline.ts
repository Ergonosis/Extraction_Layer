import { api } from './client'

export const pipelineStates = [
  'STATE_UNSPECIFIED',
  'ACTIVE',
  'QUEUED',
  'SUCCEEDED',
  'FAILED',
  'CANCELLED',
  'UNAVAILABLE',
] as const

export type PipelineExecution = {
  execution_id: string
  state: (typeof pipelineStates)[number]
  stage: 'unification' | 'auditing' | null
}

export function isPipelineRunning(execution: PipelineExecution | null): boolean {
  return execution !== null && !['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(execution.state)
}

function parseExecution(data: unknown): PipelineExecution {
  const execution = data as Partial<PipelineExecution> | null
  if (
    !execution
    || typeof execution.execution_id !== 'string'
    || typeof execution.state !== 'string'
    || !Object.hasOwn(pipelineStates, execution.state)
    || (execution.stage !== null && execution.stage !== 'unification' && execution.stage !== 'auditing')
  ) {
    throw new Error('The server returned an unexpected pipeline response.')
  }
  return execution as PipelineExecution
}

export async function pipelineStart(): Promise<PipelineExecution> {
  const { data } = await api.post('/api/pipeline_run', undefined, { timeout: 20_000 })
  return parseExecution(data)
}

export async function pipelineStatusQuery(executionId: string, signal: AbortSignal): Promise<PipelineExecution> {
  const { data } = await api.get(`/api/pipeline_run/${encodeURIComponent(executionId)}`, { signal, timeout: 20_000 })
  const execution = parseExecution(data)
  if (execution.execution_id !== executionId) throw new Error('Unexpected pipeline execution ID.')
  return execution
}
