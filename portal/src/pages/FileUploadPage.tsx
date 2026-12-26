import { useState } from 'react'

import { CsvUploadForm } from '../components/CsvUploadForm'
import { UnificationAuditPanel } from '../components/UnificationAuditPanel'

export function FileUploadPage() {
  const [uploading, setUploading] = useState(false)

  return (
    <div className='max-w-180'>
      <header>
        <h1 className='mb-2 text-[1.75rem] font-bold text-slate-900'>File Upload</h1>
        <p className='text-base text-slate-500'>Upload a CSV file to the data pipeline.</p>
      </header>

      <CsvUploadForm uploading={uploading} setUploading={setUploading} pipelineBusy={false} />
      <UnificationAuditPanel disabled={uploading} />
    </div>
  )
}
