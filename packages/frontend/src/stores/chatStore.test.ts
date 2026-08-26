import { beforeEach, describe, expect, it } from 'vitest'
import type { AgentStep } from '@/api/chat'
import { useChatStore } from './chatStore'

const step: AgentStep = {
    n: 1,
    kind: 'tool_call',
    tool: 'search_paper',
    args: { query: 'ablation' },
    status: 'running',
}

describe('chatStore streaming lifecycle', () => {
    beforeEach(() => {
        useChatStore.setState({ streamingMessage: null })
    })

    it('accumulates live agent steps while streaming', () => {
        const { startStreaming, appendStep } = useChatStore.getState()
        startStreaming('temp-1')
        appendStep(step)

        expect(useChatStore.getState().streamingMessage?.agent_steps).toEqual([step])
    })

    it('replaces live steps with the authoritative list from the done event', () => {
        const { startStreaming, appendStep, finalizeStreaming } = useChatStore.getState()
        startStreaming('temp-1')
        appendStep(step)

        const authoritative: AgentStep[] = [
            { n: 1, kind: 'tool_result', tool: 'search_paper', status: 'ok', summary: '2 chunks' },
        ]
        finalizeStreaming('msg-1', [], authoritative, 'agent')

        expect(useChatStore.getState().streamingMessage?.agent_steps).toEqual(authoritative)
    })

    it('drops live steps when a one-shot fallback reports none', () => {
        const { startStreaming, appendStep, finalizeStreaming } = useChatStore.getState()
        startStreaming('temp-1')
        appendStep(step)

        // The agent run was thrown away and replaced by a classic reply; its
        // trace must not caption the answer that search never informed.
        finalizeStreaming('msg-1', [], null, 'oneshot')

        const finished = useChatStore.getState().streamingMessage
        expect(finished?.agent_steps).toEqual([])
        expect(finished?.mode).toBe('oneshot')
        expect(finished?.isStreaming).toBe(false)
    })
})
