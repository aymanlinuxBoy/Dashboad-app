import { useState } from 'react'
import { age, resourceKey, type Resource } from './resourceModel'
import ResourceStatus from './ResourceStatus'

const BATCH_SIZE = 100

// Limit DOM work without limiting search or sorting. The parent resets this on scope/filter changes.
export default function ResourceRows({ items, chosen, onSelect }: {
  items: Resource[]; chosen: Resource | undefined; onSelect: (item: Resource) => void
}) {
  const [limit, setLimit] = useState(BATCH_SIZE)
  return <>
    {items.slice(0, limit).map(item => <button className="rb-row" key={resourceKey(item)}
      aria-current={chosen === item} onClick={() => onSelect(item)}>
      <span className="rb-name" title={[item.namespace, item.name].filter(Boolean).join(' / ')}>
        {item.namespace && <small>{item.namespace}</small>}{item.name}
      </span>
      <span><ResourceStatus value={item.status}/>{item.ready && <small>{item.ready} ready</small>}</span>
      <small title={item.created ? new Date(item.created).toLocaleString() : undefined}>{age(item.created)}</small>
    </button>)}
    {items.length > limit && <button className="rb-more" onClick={() => setLimit(n => n + BATCH_SIZE)}>
      Show more resources <small>{limit} of {items.length}</small>
    </button>}
  </>
}
