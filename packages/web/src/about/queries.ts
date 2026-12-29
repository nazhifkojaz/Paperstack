import { queryOptions } from '@tanstack/react-query'
import { getAbout } from 'api-client'
import { ask } from '@/api'

/** Who runs this copy of Paperstack. It only changes when the server is set up again. */
export const aboutQuery = queryOptions({
  queryKey: ['about'],
  queryFn: ({ signal }) => ask(getAbout({ signal })),
  staleTime: Infinity,
})
