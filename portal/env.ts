export type EnvConfigBackend = { MAX_UPLOAD_BYTES: string; [key: string]: string }

export function validateEnvConfigBackend(o: object): o is EnvConfigBackend {
  return 'MAX_UPLOAD_BYTES' in o && !!o.MAX_UPLOAD_BYTES
}
