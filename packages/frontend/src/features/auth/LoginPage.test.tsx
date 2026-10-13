import { describe, it, expect, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { LoginPage } from './LoginPage'
import { API_URL } from '@/lib/config'

const mockLocation = { href: '' }
Object.defineProperty(window, 'location', {
    value: mockLocation,
    writable: true,
})

describe('LoginPage', () => {
    beforeEach(() => {
        mockLocation.href = ''
    })

    it('names the product and says what it does', () => {
        render(<LoginPage />)
        expect(screen.getByRole('heading', { level: 1, name: 'Paperstack' })).toBeInTheDocument()
        expect(
            screen.getByText('Read, annotate, and ask questions of your papers.'),
        ).toBeInTheDocument()
    })

    it.each([
        ['Continue with Google', 'google'],
        ['Continue with GitHub', 'github'],
    ])('%s starts that provider’s OAuth flow', (label, provider) => {
        render(<LoginPage />)
        fireEvent.click(screen.getByRole('button', { name: label }))
        expect(mockLocation.href).toBe(`${API_URL}/auth/${provider}/login`)
    })

    it('keeps the card furniture out of the accessibility tree', () => {
        render(<LoginPage />)
        // The placeholder call number is decoration; a screen reader should
        // meet the heading, the tagline, and the two buttons, nothing else.
        expect(screen.getByText('yourhandle').closest('[aria-hidden]')).not.toBeNull()
    })
})
