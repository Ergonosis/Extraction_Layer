import { useId } from 'react'
import { useSearchParams } from 'react-router-dom'

import { CrmTokenSetup } from './CrmTokenSetup'
import './AdminTabs.css'

const INTEGRATION_TYPES = [{ id: 'crm', label: 'CRM integration' }]

export function IntegrationsSetup({ organizationId }: { organizationId?: number }) {
  const id = useId()
  const [params, setParams] = useSearchParams()
  const requested = params.get('integration') ?? (params.get('tab') === 'crm' ? 'crm' : '')
  const selected = INTEGRATION_TYPES.some(type => type.id === requested) ? requested : ''

  function select(value: string) {
    const next = new URLSearchParams(params)
    next.set('tab', 'integrations')
    if (value) next.set('integration', value)
    else next.delete('integration')
    setParams(next)
  }

  return (
    <div className='admin-panel-stack'>
      <section className='admin-panel admin-select-panel' aria-label='Integration type'>
        <label htmlFor={id}>Integration type</label>
        <select id={id} value={selected} onChange={event => select(event.target.value)}>
          <option value=''>Select an integration type</option>
          {INTEGRATION_TYPES.map(type => (
            <option key={type.id} value={type.id}>
              {type.label}
            </option>
          ))}
        </select>
      </section>
      {selected === 'crm' && <CrmTokenSetup organizationId={organizationId} />}
    </div>
  )
}
