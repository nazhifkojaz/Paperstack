import { Outlet } from '@tanstack/react-router'
import { useEffect } from 'react'
import { AddingContext, useAddingQueue } from '@/library/adding'

/** Around every page after signing in, so that adding papers goes on while someone
 *  opens another page. */
export function SignedIn() {
  const adding = useAddingQueue()
  useEffect(ignoreDroppedFiles, [])
  return (
    <AddingContext value={adding}>
      <Outlet />
    </AddingContext>
  )
}

/** The browser would leave the app to open a file that is dropped where nothing takes
 *  it. DropAnywhere does take it, on pages where papers can be added. */
function ignoreDroppedFiles() {
  const refuse = (event: DragEvent) => {
    if (event.defaultPrevented || !event.dataTransfer?.types.includes('Files')) return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'none'
  }
  window.addEventListener('dragover', refuse)
  window.addEventListener('drop', refuse)
  return () => {
    window.removeEventListener('dragover', refuse)
    window.removeEventListener('drop', refuse)
  }
}
