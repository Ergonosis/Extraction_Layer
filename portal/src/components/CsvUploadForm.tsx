import { isAxiosError } from 'axios'
import { type SubmitEvent, useState } from 'react'

import { api } from '../api/client'
import { userFacingApiError } from '../api/errors'
import { useToast } from '../context/ToastContext'

const inputClassName = 'w-full min-w-0 rounded-md border border-slate-300 bg-white px-3 py-2.5'

const MAX_UPLOAD_BYTES = Number.parseInt(__ENV_CONFIG_BACKEND__.MAX_UPLOAD_BYTES)
const isStaging = __ENV_CONFIG_BACKEND__.APP_ENV === 'staging'
const maxUploadSize = `${(MAX_UPLOAD_BYTES / 1024 ** 2).toLocaleString('en-US')} MiB`
const fileTooLargeError = `Choose a CSV file smaller than ${maxUploadSize}.`

function getFileSizeError(file: File | undefined) {
  return file && file.size >= MAX_UPLOAD_BYTES ? fileTooLargeError : undefined
}

type UploadResult = { uri: string; row_count: number }

type CsvUploadFormProps = { uploading: boolean; setUploading: (uploading: boolean) => void; pipelineBusy: boolean }

export function CsvUploadForm({ uploading, setUploading, pipelineBusy }: CsvUploadFormProps) {
  const { pushToast } = useToast()
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<UploadResult | null>(null)

  async function handleSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (uploading || pipelineBusy) return

    const form = new FormData(event.currentTarget)
    const file = form.get('file')
    setError(null)
    setResult(null)

    if (!(file instanceof File) || !file.name || file.size === 0) {
      setError('Choose a non-empty CSV file.')
      return
    }
    if (!file.name.toLowerCase().endsWith('.csv')) {
      setError('Choose a file with the .csv extension.')
      return
    }
    const sizeError = getFileSizeError(file)
    if (sizeError) {
      setError(sizeError)
      return
    }

    const csvType = form.get('type')
    const body = new FormData()
    body.append('file', file)
    setUploading(true)

    try {
      const { data } = await api.post<UploadResult>('/api/upload', body, {
        params: { type: typeof csvType === 'string' ? csvType : '' },
        timeout: 60_000,
      })
      if (typeof data?.uri !== 'string' || typeof data.row_count !== 'number') {
        setError('The server returned an unexpected upload response.')
        return
      }
      setResult(data)
    } catch (err) {
      const message =
        isAxiosError(err) && err.response?.status === 413 ?
          `Upload exceeds the ${maxUploadSize} limit. Choose a smaller CSV file.`
        : userFacingApiError(err, 'Upload failed. Try again.')
      setError(message)
      pushToast({ kind: 'error', message })
    } finally {
      setUploading(false)
    }
  }

  return (
    <>
      <form className='mt-6 rounded-xl border border-slate-200 bg-white p-6' method='post' onSubmit={handleSubmit}>
        <fieldset
          className='grid min-w-0 gap-3 border-0 p-0 **:focus-visible:outline-2 **:focus-visible:outline-offset-2 **:focus-visible:outline-blue-600'
          disabled={uploading || pipelineBusy}
        >
          <label className='font-semibold' htmlFor='upload-type'>
            Data type
          </label>
          <select className={inputClassName} id='upload-type' name='type' defaultValue='crm'>
            <option value='crm'>CRM</option>
            <option value='bd-txn'>BD transactions</option>
            <option value='bd-accts'>BD accounts</option>
            <option value='bd-hold'>BD holdings</option>
          </select>

          <label className='font-semibold' htmlFor='upload-file'>
            CSV file
          </label>
          <p className='text-sm text-slate-500' id='upload-file-hint'>
            CSV files only. File must be smaller than {maxUploadSize}.
          </p>
          <input
            className={inputClassName}
            id='upload-file'
            name='file'
            type='file'
            accept='.csv,text/csv'
            aria-describedby={error === fileTooLargeError ? 'upload-file-hint upload-error' : 'upload-file-hint'}
            aria-invalid={error === fileTooLargeError}
            onChange={event => {
              const sizeError = getFileSizeError(event.currentTarget.files?.[0])
              event.currentTarget.setCustomValidity(sizeError ?? '')
              setError(sizeError || null)
              setResult(null)
            }}
            required
          />

          <div className='flex flex-wrap items-center gap-3'>
            <button
              className='cursor-pointer rounded-md bg-blue-600 px-5 py-2.5 font-semibold text-white disabled:cursor-wait disabled:opacity-60'
              type='submit'
            >
              {uploading ? 'Uploading…' : 'Upload CSV'}
            </button>
            {isStaging && (
              <p
                className='rounded-md border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-sm font-medium text-amber-900'
                role='alert'
              >
                Warning: Staging environment — uploads go to the staging GCS bucket and are separate from production.
              </p>
            )}
          </div>
        </fieldset>
      </form>

      {error && (
        <p className='mt-4 text-red-700' id='upload-error' role='alert'>
          {error}
        </p>
      )}
      {result && (
        <div className='mt-4 rounded-lg bg-emerald-50 p-4 wrap-anywhere text-emerald-800 [&_p]:mb-1' role='status'>
          <p>Uploaded {result.row_count.toLocaleString()} rows.</p>
          <p>{result.uri}</p>
        </div>
      )}
    </>
  )
}
