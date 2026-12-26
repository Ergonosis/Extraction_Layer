export type EnvConfigBackend = { MAX_UPLOAD_BYTES: string; APP_ENV: 'prod' | 'staging' | 'dev'; [key: string]: string }

export function validateEnvConfigBackend(o: object): o is EnvConfigBackend {
  return (
    'MAX_UPLOAD_BYTES' in o
    && !!o.MAX_UPLOAD_BYTES
    && 'APP_ENV' in o
    && ['prod', 'staging', 'dev' as any].includes(o.APP_ENV)
  )
}
