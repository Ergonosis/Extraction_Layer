import type { EnvConfigBackend } from '../env'

declare global {
  const __ENV_CONFIG_BACKEND__: EnvConfigBackend
}
