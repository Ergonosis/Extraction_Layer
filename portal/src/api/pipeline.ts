import { api } from './client'

export type PipelineName = 'unification' | 'auditing'

export type PipelineStartResult = { execution_id: string; pipeline_name: PipelineName }

export async function pipelineStart(pipelineName: PipelineName): Promise<PipelineStartResult> {
  const { data } = await api.post(`/api/pipeline_run/${pipelineName}`, undefined, { timeout: 30_000 })
  const res = data as Partial<PipelineStartResult> | null
  if (
    !res
    || typeof res.execution_id !== 'string'
    || (res.pipeline_name !== 'unification' && res.pipeline_name !== 'auditing')
  ) {
    throw new Error('The server returned an unexpected pipeline response.')
  }
  return res as PipelineStartResult
}
