import { isAxiosError } from 'axios'
import { type SubmitEvent, useState } from 'react'

import { api } from '../api/client'
import { userFacingApiError } from '../api/errors'

const inputClassName = 'w-full min-w-0 rounded-md border border-slate-300 bg-white px-3 py-2.5'

type UploadResult = { uri: string; row_count: number }

export function FileUploadPage() {
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<UploadResult | null>(null)

  async function handleSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (uploading) return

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
      if (isAxiosError(err) && err.response?.status === 413) {
        setError('The multipart upload must be under 10 MiB.')
      } else {
        setError(userFacingApiError(err, 'Upload failed. Try again.'))
      }
    } finally {
      setUploading(false)
    }
  }

  return (
    <div className='max-w-180'>
      <header>
        <h1 className='mb-2 text-[1.75rem] font-bold text-slate-900'>File Upload</h1>
        <p className='text-base text-slate-500'>Upload a CSV file to the data pipeline.</p>
      </header>

      <form className='mt-6 rounded-xl border border-slate-200 bg-white p-6' method='post' onSubmit={handleSubmit}>
        <fieldset
          className='grid min-w-0 gap-3 border-0 p-0 **:focus-visible:outline-2 **:focus-visible:outline-offset-2 **:focus-visible:outline-blue-600'
          disabled={uploading}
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
          <input className={inputClassName} id='upload-file' name='file' type='file' accept='.csv,text/csv' required />

          <button
            className='cursor-pointer justify-self-start rounded-md bg-blue-600 px-5 py-2.5 font-semibold text-white disabled:cursor-wait disabled:opacity-60'
            type='submit'
          >
            {uploading ? 'Uploading…' : 'Upload CSV'}
          </button>
        </fieldset>
      </form>

      {error && (
        <p className='mt-4 text-red-700' role='alert'>
          {error}
        </p>
      )}
      {result && (
        <div className='mt-4 rounded-lg bg-emerald-50 p-4 wrap-anywhere text-emerald-800 [&_p]:mb-1' role='status'>
          <p>Uploaded {result.row_count.toLocaleString()} rows.</p>
          <p>{result.uri}</p>
        </div>
      )}
    </div>
  )
}
