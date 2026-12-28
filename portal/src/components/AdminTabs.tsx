import { type KeyboardEvent, type ReactNode, useId } from 'react'
import { useSearchParams } from 'react-router-dom'

import './AdminTabs.css'

export type AdminTab = { id: string; label: string; aliases?: string[]; content: () => ReactNode }

export function AdminTabs({ tabs, label }: { tabs: AdminTab[]; label: string }) {
  const [params, setParams] = useSearchParams()
  const prefix = useId()
  const requested = params.get('tab') ?? ''
  const active = tabs.find(tab => tab.id === requested || tab.aliases?.includes(requested)) ?? tabs[0]

  function select(id: string) {
    const next = new URLSearchParams(params)
    next.set('tab', id)
    setParams(next)
  }

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let nextIndex: number | undefined
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length
    else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length
    else if (event.key === 'Home') nextIndex = 0
    else if (event.key === 'End') nextIndex = tabs.length - 1
    if (nextIndex === undefined) return
    event.preventDefault()
    const next = tabs[nextIndex]
    if (!next) return
    select(next.id)
    document.getElementById(`${prefix}-tab-${next.id}`)?.focus()
  }

  if (!active) return null

  return (
    <div>
      <div className='admin-tabs' role='tablist' aria-label={label}>
        {tabs.map((tab, index) => (
          <button
            key={tab.id}
            id={`${prefix}-tab-${tab.id}`}
            type='button'
            role='tab'
            aria-selected={tab.id === active.id}
            aria-controls={`${prefix}-panel`}
            tabIndex={tab.id === active.id ? 0 : -1}
            className={tab.id === active.id ? 'admin-tab admin-tab-active' : 'admin-tab'}
            onClick={() => select(tab.id)}
            onKeyDown={event => onKeyDown(event, index)}
          >
            {tab.label}
          </button>
        ))}
      </div>
      <div id={`${prefix}-panel`} role='tabpanel' aria-labelledby={`${prefix}-tab-${active.id}`} tabIndex={0}>
        <div key={active.id}>{active.content()}</div>
      </div>
    </div>
  )
}
