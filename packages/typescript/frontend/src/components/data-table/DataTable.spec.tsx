/** @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { DataTable, type DataTableColumn } from './DataTable'

type Row = { id: string; name: string; date: string; owner: string }

const columns: DataTableColumn<Row>[] = [
  { field: 'name', headerName: 'Name', flex: 2, minWidth: 100 },
  { field: 'date', headerName: 'Date', width: 130 },
  { field: 'owner', headerName: 'Owner', flex: 1, minWidth: 80 },
]

// jsdom has no layout: give each header cell the width it would have on screen.
const screenWidths: Record<string, number> = { name: 400, date: 130, owner: 200 }

function template(): string {
  return (screen.getAllByRole('row')[0] as HTMLElement).style.gridTemplateColumns
}

describe('DataTable column resize', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it('keeps the columns on the left at their width while a column is resized', () => {
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      const id = this.dataset.columnId ?? (this.parentElement as HTMLElement | null)?.dataset.columnId
      const width = id ? screenWidths[id] : 0
      return { width, height: 40, x: 0, y: 0, top: 0, left: 0, right: width, bottom: 40, toJSON: () => ({}) } as DOMRect
    })
    render(
      <DataTable
        aria-label="Rows"
        rows={[{ id: '1', name: 'a', date: 'b', owner: 'c' }]}
        columns={columns}
      />,
    )
    expect(template()).toBe('minmax(100px, 2fr) 130px minmax(80px, 1fr)')

    // Narrowing Date by 10px: Name stays at its 400px on screen instead of taking the width given up.
    fireEvent.keyDown(screen.getByRole('separator', { name: 'Resize Date' }), { key: 'ArrowLeft' })
    expect(template()).toBe('400px 120px minmax(80px, 1fr)')

    // Dragging: Date follows the pointer exactly, Owner (on the right) still flexes.
    const handle = screen.getByRole('separator', { name: 'Resize Date' })
    screenWidths.date = 120
    fireEvent.pointerDown(handle, { clientX: 500, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 470, pointerId: 1 })
    fireEvent.pointerUp(handle, { pointerId: 1 })
    expect(template()).toBe('400px 90px minmax(80px, 1fr)')
  })
})
