import { useQuery } from '@tanstack/react-query'
import { accountQuery } from '@/settings/queries'
import { asSize } from '@/settings/UsageSection'
import { buttonClass } from '@/ui/Button'

/** The browser downloads it by itself. It's written while it is being sent, so there is
 *  nothing to wait for first. */
export const EXPORT_ADDRESS = '/v2/account/export'

export function ExportSection() {
  const account = useQuery(accountQuery).data
  return (
    <div className="flex flex-col items-start gap-4">
      <p>
        One ZIP file with your PDFs, a text file per paper with your highlights, notes and
        chats, your collections, and a BibTeX file for other reference managers.
      </p>
      <a href={EXPORT_ADDRESS} download className={buttonClass()}>
        Download everything
      </a>
      {account && account.bytes > 0 && (
        <p className="text-soft">
          About {asSize(account.bytes)}. Keep this browser open until it’s done.
        </p>
      )}
    </div>
  )
}
