import { useState } from 'react'
import { Input } from '@/components/ui/input'

export const MAX_INTERESTS = 5
export const MAX_INTEREST_LENGTH = 40

type Variant = 'card' | 'settings'

export interface SubjectsInputProps {
    value: string[]
    onChange: (next: string[]) => void
    /** `card` is the catalogue-card signup screen, `settings` the app dialog. */
    variant: Variant
    /** Set by the caller so its own <label htmlFor> keeps pointing at the field. */
    inputId: string
}

// Only the styling differs between the two screens, so only the styling is
// parameterised. Keeping the two class sets next to each other is also what
// makes it obvious when one grows an affordance the other is missing.
interface VariantStyles {
    list: string
    chip: string
    index: string
    indexStyle?: React.CSSProperties
    remove: string
    removeStyle?: React.CSSProperties
}

const styles: Record<Variant, VariantStyles> = {
    card: {
        list: 'flex flex-wrap gap-x-4 gap-y-1',
        chip: 'auth-callno text-xs flex items-center gap-1.5',
        index: '',
        indexStyle: { color: 'var(--ink-soft)' },
        remove: 'hover:opacity-70',
        removeStyle: { color: 'var(--ink-soft)' },
    },
    settings: {
        list: 'flex flex-wrap gap-2 mb-1',
        chip: 'inline-flex items-center gap-1 rounded border border-border px-2 py-0.5 text-xs',
        index: 'text-muted-foreground',
        remove: 'text-muted-foreground hover:text-foreground',
    },
}

/**
 * The subject-tracings chip field, shared by the signup card and Settings.
 *
 * The two screens look nothing alike, but their rules are identical — cap at
 * five, case-insensitive de-duplication, commit on Enter, comma or blur,
 * backspace removes the last chip — and they were separate copies of all of it
 * before this, along with the constants and the numbered list markup. A change
 * to any rule had to land in both or the screens would quietly disagree.
 *
 * The caps here are a courtesy to the user, not the authority: the server
 * truncates and de-duplicates again in app/schemas/profile.py, because a
 * client-side cap is only ever advice.
 */
export function SubjectsInput({ value, onChange, variant, inputId }: SubjectsInputProps) {
    const [draft, setDraft] = useState('')
    const s = styles[variant]

    const commit = () => {
        const next = draft.trim().slice(0, MAX_INTEREST_LENGTH)
        if (!next) return
        if (value.some((i) => i.toLowerCase() === next.toLowerCase())) {
            setDraft('')
            return
        }
        if (value.length >= MAX_INTERESTS) return
        onChange([...value, next])
        setDraft('')
    }

    const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
        if (e.key === 'Enter' || e.key === ',') {
            e.preventDefault()
            commit()
        } else if (e.key === 'Backspace' && !draft && value.length) {
            onChange(value.slice(0, -1))
        }
    }

    const fieldProps = {
        id: inputId,
        value: draft,
        placeholder: 'Add a subject',
        maxLength: MAX_INTEREST_LENGTH,
        onChange: (e: React.ChangeEvent<HTMLInputElement>) => setDraft(e.target.value),
        onKeyDown,
        onBlur: commit,
    }

    return (
        <>
            {value.length > 0 && (
                // A numbered list, because on a real catalogue card the subject
                // tracings genuinely are numbered.
                <ol className={s.list}>
                    {value.map((interest, i) => (
                        <li key={interest} className={s.chip}>
                            <span className={s.index} style={s.indexStyle}>
                                {i + 1}.
                            </span>
                            {interest}
                            <button
                                type="button"
                                aria-label={`Remove ${interest}`}
                                onClick={() => onChange(value.filter((x) => x !== interest))}
                                className={s.remove}
                                style={s.removeStyle}
                            >
                                ×
                            </button>
                        </li>
                    ))}
                </ol>
            )}
            {value.length < MAX_INTERESTS &&
                (variant === 'card' ? (
                    <div className="auth-field auth-rule pb-1">
                        <input {...fieldProps} className="auth-input auth-callno text-xs" />
                    </div>
                ) : (
                    <Input {...fieldProps} />
                ))}
        </>
    )
}
