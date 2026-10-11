/**
 * The dashboard's key column: our key is the spend marker, and a user's own
 * key is named by the provider that billed it, so BYOK stays traceable per
 * source even though there's no BYOK catalog to look names up in.
 */
import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { KeyChip } from './AdminPrimitives'

describe('KeyChip', () => {
    it.each([
        ['app', 'opencode', 'app key'],
        ['app', 'anthropic', 'app key'],
        ['byok', 'openrouter', 'OpenRouter key'],
        ['byok', 'opencode-go', 'OpenCode Go key'],
        ['byok', 'opencode-zen', 'OpenCode Zen key'],
        // Usage from before sources existed, or a provider this build doesn't know.
        ['byok', 'openai', 'BYOK'],
        ['byok', undefined, 'BYOK'],
    ])('%s on %s reads "%s"', (keyMode, provider, label) => {
        render(<KeyChip keyMode={keyMode} provider={provider} />)
        expect(screen.getByText(label)).toBeInTheDocument()
    })
})
