import type { UpstreamModelEntry } from 'api-client'
import { type ReactNode, useId, useState } from 'react'
import { providerName } from '@/admin/format'
import type { Provider } from '@/admin/queries'
import type { Lists, Served } from '@/admin/upstream'

/** Who gets the bill. */
const PAID_FROM: Record<Provider, string> = {
  anthropic: 'Claude, paid from our monthly API credits',
  opencode: 'OpenCode, paid from our Go plan',
}

type Props = {
  label: string
  providers: Provider[]
  lists: Lists
  value: Served | null
  onChange: (served: Served | null) => void
  /** What it means to pick nothing, if that is allowed. */
  none?: string
  children?: ReactNode
}

/** Picks a model from what the providers list. Lists can be behind or fail to load, so
 *  any id can be typed as well. */
export function UpstreamField(props: Props) {
  const { label, providers, lists, value, onChange, none, children } = props
  const id = useId()
  const [isTyping, setIsTyping] = useState(false)

  // Ids have no spaces. Without an id, it is the way to type one.
  function choose(option: string) {
    const [name, model = ''] = option.split(' ')
    const provider = providers.find((one) => one === name)
    setIsTyping(provider !== undefined && model === '')
    onChange(provider ? { provider, id: model } : null)
  }

  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <select
        id={id}
        aria-describedby={`${id}-note`}
        value={value ? `${value.provider} ${isTyping ? '' : value.id}` : ''}
        onChange={(event) => choose(event.target.value)}
        className="h-11 border-b border-soft bg-stock"
      >
        {none ? (
          <option value="">{none}</option>
        ) : (
          <option value="" disabled>
            Pick a model
          </option>
        )}
        {providers.map((provider) => {
          const models = lists[provider]?.models ?? []
          const isMissing =
            value?.provider === provider &&
            !isTyping &&
            !models.some((model) => model.id === value.id)
          return (
            <optgroup key={provider} label={PAID_FROM[provider]}>
              {isMissing && <option value={`${provider} ${value.id}`}>{value.id}</option>}
              {models.map((model) => (
                <option
                  key={model.id}
                  value={`${provider} ${model.id}`}
                  disabled={model.unsupported}
                >
                  {model.id + remark(model)}
                </option>
              ))}
              <option value={`${provider} `}>Type the id of another one</option>
            </optgroup>
          )
        })}
      </select>
      {isTyping && value && (
        <input
          aria-label={`Id at ${providerName(value.provider)}`}
          autoFocus
          autoComplete="off"
          spellCheck={false}
          maxLength={128}
          value={value.id}
          onChange={(event) => onChange({ ...value, id: event.target.value.trim() })}
          className="h-11 border-b border-soft bg-transparent px-1 font-mono"
        />
      )}
      {providers.map((provider) => {
        const error = lists[provider]?.error
        return error && <p key={provider}>{error}</p>
      })}
      <div id={`${id}-note`} className="flex flex-col gap-1 text-[0.8125rem] text-soft">
        {value && providers.length > 1 && <p>{PAID_FROM[value.provider]}.</p>}
        {children}
      </div>
    </div>
  )
}

function remark({ unsupported, deprecated }: UpstreamModelEntry): string {
  if (unsupported) return ' (refused)'
  return deprecated ? ' (retiring)' : ''
}
