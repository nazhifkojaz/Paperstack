/**
 * Unit tests for the shared model picker: what you typed, exactly, ranks
 * first, and a disabled option says why and can't be picked.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent, within } from '@testing-library/react'
import { ModelPicker, type PickerGroup } from './ModelPicker'

const GROUPS: PickerGroup[] = [
    {
        key: 'opencode-zen',
        title: 'OpenCode Zen',
        allowCustom: true,
        options: [
            { value: 'deepseek/deepseek-v4-flash-vision-exp', primary: 'deepseek/deepseek-v4-flash-vision-exp', mono: true },
            { value: '~deepseek/deepseek-v4-flash-latest', primary: '~deepseek/deepseek-v4-flash-latest', mono: true },
            { value: 'deepseek/deepseek-v4-flash', primary: 'deepseek/deepseek-v4-flash', mono: true },
            { value: 'x/locked', primary: 'x/locked', disabled: 'Paid plan' },
        ],
    },
]

function renderPicker(onChange = vi.fn()) {
    render(
        <>
            <span id="label">Model</span>
            <ModelPicker id="picker" labelId="label" groups={GROUPS} value={null} onChange={onChange} />
        </>,
    )
    fireEvent.click(screen.getByRole('combobox', { name: 'Model' }))
    return onChange
}

describe('ModelPicker', () => {
    it('ranks the id you typed above ids that merely contain it', () => {
        renderPicker()
        fireEvent.change(screen.getByRole('searchbox', { name: 'Search models' }), {
            target: { value: 'deepseek-v4-flash' },
        })

        const options = within(screen.getByRole('group', { name: 'OpenCode Zen' })).getAllByRole('option')
        expect(options[0]).toHaveTextContent('deepseek/deepseek-v4-flash')
        expect(options[0]).not.toHaveTextContent('vision')
    })

    it('a disabled option says why and can’t be picked', () => {
        const onChange = renderPicker()
        const locked = screen.getByRole('option', { name: /^x\/locked/ })

        expect(locked).toHaveAttribute('aria-disabled', 'true')
        expect(locked).toHaveTextContent('Paid plan')
        fireEvent.click(locked)
        expect(onChange).not.toHaveBeenCalled()
    })
})
