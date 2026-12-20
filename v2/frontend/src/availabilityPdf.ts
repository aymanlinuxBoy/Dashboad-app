import { jsPDF } from 'jspdf'
import { autoTable } from 'jspdf-autotable'
import { duration, nodeRingUp, type ClusterReport } from './availabilityData.ts'

const ink = '#192C48'
const muted = '#506480'
const blue = '#2555BF'
const amber = '#914B08'
const red = '#AE2C39'
const upColor = '#09805F'
const downColor = '#C82E44'
const noDataColor = '#BCC8D9'
const margin = { left: 36, right: 36, top: 66, bottom: 58 }

function drawRing(doc: jsPDF, x: number, y: number, radius: number, up: number | null) {
  doc.saveGraphicsState()
  doc.setLineWidth(radius * 0.21)
    .setDrawColor(up === null ? noDataColor : up === 0 ? downColor : upColor)
    .circle(x, y, radius, 'S')
  if (up !== null && up > 0 && up < 100) {
    // jsPDF draws counterclockwise from three o'clock. Start downtime at twelve.
    const length = 2 * Math.PI * radius
    const down = length * (1 - up / 100)
    doc.setDrawColor(downColor).setLineDashPattern([down, length - down], 0.75 * length)
      .circle(x, y, radius, 'S')
  }
  doc.restoreGraphicsState()
}

function utc(time: string) {
  return time.replace('T', ' ').slice(0, 19) + ' UTC'
}

function notesFor(report: ClusterReport) {
  const { data, error, statusError, statusAt, notReady } = report
  const notes: string[] = []
  if (error) notes.push((data ? 'Refresh failed. Showing the previous result. ' : 'Availability unavailable. ') + error)
  if (!data) return notes
  if (!data.nodes.length) notes.push('No node data returned for this window.')
  if (data.warning) notes.push(data.warning)
  for (const [key, message] of Object.entries(data.errors)) notes.push(key + ' - ' + message)
  if (statusError) notes.push('Current node status unavailable. ' + statusError)
  else if (!statusAt) notes.push('Current node status was still loading at export.')
  const missing = [...notReady].filter(name => !data.nodes.some(n => n.node === name))
  if (missing.length) notes.push('NotReady nodes without availability samples - ' + missing.join(', '))
  return notes
}

function drawCluster(doc: jsPDF, report: ClusterReport, vm: boolean) {
  const { data, title, totals, clusterUp, reboots, readiness, statusAt } = report
  const width = doc.internal.pageSize.getWidth() - margin.left - margin.right
  doc.setTextColor(ink).setFont('helvetica', 'bold').setFontSize(22).text(title, margin.left, 87)
  let y = 106
  if (data) {
    doc.setFont('helvetica', 'normal').setFontSize(10).setTextColor(muted)
      .text(utc(data.window.start) + '  to  ' + utc(data.window.end), margin.left, y)
    y += 18
    if (data.nodes.length) {
      const metrics = [
        ['Total uptime', duration(totals.up)],
        ['Nodes', String(data.nodes.length)],
        ['Total downtime', duration(totals.down)],
        ['No data', duration(totals.noData)],
      ]
      if (vm) metrics.push(['Reboots', String(reboots)])
      const cellWidth = (width - 76) / metrics.length
      doc.setFillColor('#EDF3FC').roundedRect(margin.left, y, width, 78, 5, 5, 'F')
      drawRing(doc, margin.left + 39, y + 39, 28, clusterUp)
      doc.setFont('helvetica', 'bold').setFontSize(11).setTextColor(ink)
        .text(clusterUp === null ? 'No data' : clusterUp.toFixed(2) + '%', margin.left + 39, y + 39,
          { align: 'center', baseline: 'middle' })
      metrics.forEach(([label, value], index) => {
        const x = margin.left + 76 + index * cellWidth + 7
        doc.setFont('helvetica', 'normal').setFontSize(9).setTextColor(muted).text(label, x, y + 30)
        doc.setFont('helvetica', 'bold').setFontSize(14).setTextColor(index ? ink : blue)
        doc.setFontSize(Math.min(14, 14 * (cellWidth - 14) / doc.getTextWidth(value))).text(value, x, y + 51)
      })
      y += 96
      doc.setFont('helvetica', 'normal').setFontSize(9).setTextColor(muted)
      const legend = [['Up', upColor], ['Down', downColor], ['No data', noDataColor]]
      legend.forEach(([label, color], index) => {
        const x = margin.left + 4 + index * 52
        doc.setFillColor(color).circle(x, y - 3, 3.5, 'F').text(label, x + 8, y)
      })
      doc.text('Down means the node is currently NotReady. Percentages cover the selected window.', margin.left + 168, y)
      y += 16
      doc.text('Uptime excludes missing samples. Durations are summed across nodes and rounded to the nearest minute.', margin.left, y)
        .text('Availability refreshed ' + utc(data.updatedAt) + (statusAt ? '     /     Kubernetes status at ' + utc(statusAt) : ''), margin.left, y + 14)
      y += 30
    }
  }

  const notes = notesFor(report)
  if (notes.length) {
    autoTable(doc, {
      margin, startY: y, theme: 'plain', body: notes.map(note => [note]),
      styles: { fontSize: 9, textColor: amber, fillColor: '#FFF5E4', cellPadding: 7 },
      didDrawPage: ({ cursor }) => { if (cursor) y = cursor.y + 14 },
    })
  }
  if (!data?.nodes.length) return

  const headers = ['Node', 'K8s status', 'Uptime', 'Up', 'Down', 'No data']
  if (vm) headers.push('Reboots')
  autoTable(doc, {
    margin, startY: y, head: [headers], rowPageBreak: 'avoid',
    headStyles: { fillColor: ink, textColor: '#FFFFFF' },
    alternateRowStyles: { fillColor: '#F3F6FA' },
    styles: { fontSize: 9, cellPadding: 6, textColor: ink, valign: 'middle' },
    columnStyles: {
      0: { cellWidth: vm ? 134 : 175, fontStyle: 'bold' },
      2: { cellWidth: 74, halign: 'center', minCellHeight: 62, fontStyle: 'bold' },
    },
    didParseCell: ({ section, column, cell }) => {
      if (section === 'head' && column.index === 2) cell.styles.halign = 'center'
    },
    didDrawCell: ({ section, column, row, cell }) => {
      if (section !== 'body' || column.index !== 2) return
      const node = data.nodes[row.index]
      drawRing(doc, cell.x + cell.width / 2, cell.y + cell.height / 2, 23, nodeRingUp(node, report.notReady.has(node.node)))
    },
    body: data.nodes.map(n => {
      const ready = readiness.get(n.node)
      const pct = n.uptimePct
      const uptime = pct === null ? 'No data' : pct.toFixed(2) + '%'
      return [
        n.node,
        { content: ready === undefined ? 'Unknown' : ready ? 'Ready' : 'NotReady', styles: { textColor: ready === false ? red : muted } },
        ready === false ? 'Down\n' + uptime : uptime,
        duration(n.uptimeSeconds), duration(n.downtimeSeconds), duration(n.noDataSeconds),
        ...(vm ? [n.reboots] : []),
      ]
    }),
  })
}

export function createAvailabilityPdf(reports: ClusterReport[], level: string, days: string, generated: Date) {
  const doc = new jsPDF({ unit: 'pt', format: 'a4', compress: true })
  doc.setProperties({ title: 'Node availability report', author: 'ClusterPulse' })
  const vm = level === 'vm'
  const source = vm ? 'VM level (node-exporter)' : 'Kubernetes Ready'
  const right = doc.internal.pageSize.getWidth() - margin.right
  const bottom = doc.internal.pageSize.getHeight() - 30
  const pageTitles: string[] = []
  for (const report of reports) {
    if (pageTitles.length) doc.addPage()
    drawCluster(doc, report, vm)
    while (pageTitles.length < doc.getNumberOfPages()) pageTitles.push(report.title)
  }

  pageTitles.forEach((title, i) => {
    doc.setPage(i + 1)
    doc.setFont('helvetica', 'bold').setFontSize(10).setTextColor(blue).text('ClusterPulse   /   NODE AVAILABILITY REPORT', margin.left, 38)
    doc.setTextColor(ink).text(source + '   /   Last ' + days + ' days', right, 38, { align: 'right' })
    doc.setLineWidth(0.7).setDrawColor('#CCD8E9').line(margin.left, 49, right, 49).line(margin.left, bottom - 16, right, bottom - 16)
    doc.setFont('helvetica', 'normal').setTextColor(muted).setFontSize(9)
      .text(title, margin.left, bottom)
      .text('Generated ' + utc(generated.toISOString()), 300, bottom, { align: 'center' })
      .text(`Page ${i + 1} of ${pageTitles.length}`, right, bottom, { align: 'right' })
  })
  return doc
}
