import { useState } from 'react'

import { isPipelineRunning, type PipelineExecution } from '../api/pipeline'
import { CsvUploadForm } from '../components/CsvUploadForm'
import { UnificationAuditPanel } from '../components/UnificationAuditPanel'

export function FileUploadPage() {
  const [uploading, setUploading] = useState(false)
  const [startingPipeline, setStartingPipeline] = useState(false)
  const [execution, setExecution] = useState<PipelineExecution | null>(null)
  const pipelineBusy = startingPipeline || isPipelineRunning(execution)

  return (
    <div className='max-w-180'>
      <header>
        <h1 className='mb-2 text-[1.75rem] font-bold text-slate-900'>File Upload</h1>
        <p className='text-base text-slate-500'>Upload a CSV file to the data pipeline.</p>
      </header>

      <CsvUploadForm uploading={uploading} setUploading={setUploading} pipelineBusy={pipelineBusy} />
      <UnificationAuditPanel
        uploading={uploading}
        startingPipeline={startingPipeline}
        setStartingPipeline={setStartingPipeline}
        execution={execution}
        setExecution={setExecution}
      />
    </div>
  )
}
