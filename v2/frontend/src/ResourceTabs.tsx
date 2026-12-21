import { useId, type ReactNode } from 'react'

export default function ResourceTabs<T extends string>({ title, tabs, labels, view, onChange, children }: {
  title: string; tabs: T[]; labels: Record<T, string>; view: T; onChange: (tab: T) => void; children: ReactNode
}) {
  const id = useId()
  return <>
    <div className="pod-tabs" role="tablist" aria-label={title}>
      {tabs.map((tab, i) => <button key={tab} role="tab" id={id+'-'+tab} aria-selected={view === tab}
        aria-controls={id+'-panel'} tabIndex={view === tab ? 0 : -1}
        onClick={() => onChange(tab)} onKeyDown={e => {
          if (!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)) return
          e.preventDefault()
          const next = e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length-1 :
            (i + (e.key === 'ArrowLeft' ? -1 : 1) + tabs.length) % tabs.length
          document.getElementById(id+'-'+tabs[next])?.focus()
          onChange(tabs[next])
        }}>{labels[tab]}</button>)}
    </div>
    <div role="tabpanel" tabIndex={0} id={id+'-panel'} aria-labelledby={id+'-'+view}>
      {children}
    </div>
  </>
}
