import type { ReactNode } from 'react'

type TableProps = {
  title: string
  headers: string[]
  rows: { key: string; cells: ReactNode[] }[]
  empty?: string
}

export function MetricsTable({ title, headers, rows, empty = 'No records returned.' }: TableProps) {
  return <div className="table-wrap">
    <table aria-label={title}>
      <thead><tr>{headers.map(header => <th key={header} scope="col">{header}</th>)}</tr></thead>
      <tbody>
        {rows.map(row => <tr key={row.key}>
          {row.cells.map((cell, i) => <td key={headers[i]}>{cell ?? '—'}</td>)}
        </tr>)}
        {!rows.length && <tr><td colSpan={headers.length}>{empty}</td></tr>}
      </tbody>
    </table>
  </div>
}

export function MetricsSection({ empty = 'No metrics returned.', ...table }: TableProps) {
  return <section>
    <h3>{table.title}</h3>
    {table.rows.length ? <MetricsTable {...table} /> : <p>{empty}</p>}
  </section>
}
