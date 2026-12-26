import { api } from './client'

export type PipelineStage = 'unification' | 'auditing'

export type PipelineStartResult = { execution_id: string; stage: PipelineStage }

export async function pipelineStart(stage: PipelineStage): Promise<PipelineStartResult> {
  const { data } = await api.post(`/api/pipeline_run/${stage}`, undefined, { timeout: 20_000 })
  const res = data as Partial<PipelineStartResult> | null
  if (!res || typeof res.execution_id !== 'string' || (res.stage !== 'unification' && res.stage !== 'auditing')) {
    throw new Error('The server returned an unexpected pipeline response.')
  }
  return res as PipelineStartResult
}
