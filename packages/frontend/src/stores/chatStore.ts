import { create } from 'zustand';
import type { AgentStep, ChatMode, ContextChunk } from '@/api/chat';

export interface StreamingMessage {
    id: string;
    role: 'assistant';
    content: string;
    isStreaming: boolean;
    context_chunks: ContextChunk[] | null;
    /**
     * Live agent activity, replaced by the done event's list — which is
     * authoritative even when it is empty.
     */
    agent_steps: AgentStep[];
    mode: ChatMode | null;
    error: string | null;
}

export interface AskInChatQuote {
    text: string;
    pageNumber: number;
}

interface ChatStore {
    isChatPanelOpen: boolean;
    toggleChatPanel: () => void;
    setChatPanelOpen: (open: boolean) => void;

    isChatFullscreen: boolean;
    toggleChatFullscreen: () => void;
    setChatFullscreen: (fullscreen: boolean) => void;

    activeConversationId: string | null;
    setActiveConversationId: (id: string | null) => void;

    streamingMessage: StreamingMessage | null;
    startStreaming: (tempId: string) => void;
    appendToken: (token: string) => void;
    appendStep: (step: AgentStep) => void;
    finalizeStreaming: (
        messageId: string,
        chunks: ContextChunk[],
        agentSteps?: AgentStep[] | null,
        mode?: ChatMode | null,
    ) => void;
    streamingFailed: (error: string) => void;
    clearStreaming: () => void;

    pendingAskQuote: AskInChatQuote | null;
    setPendingAskQuote: (quote: AskInChatQuote | null) => void;
}

export const useChatStore = create<ChatStore>((set) => ({
    isChatPanelOpen: false,
    toggleChatPanel: () => set((s) => ({ isChatPanelOpen: !s.isChatPanelOpen })),
    setChatPanelOpen: (open) => set({ isChatPanelOpen: open }),

    isChatFullscreen: false,
    toggleChatFullscreen: () => set((s) => ({ isChatFullscreen: !s.isChatFullscreen })),
    setChatFullscreen: (fullscreen) => set({ isChatFullscreen: fullscreen }),

    activeConversationId: null,
    setActiveConversationId: (id) => set({ activeConversationId: id }),

    streamingMessage: null,
    startStreaming: (tempId) =>
        set({ streamingMessage: { id: tempId, role: 'assistant', content: '', isStreaming: true, context_chunks: null, agent_steps: [], mode: null, error: null } }),
    appendToken: (token) =>
        set((s) => ({
            streamingMessage: s.streamingMessage
                ? { ...s.streamingMessage, content: s.streamingMessage.content + token }
                : null,
        })),
    appendStep: (step) =>
        set((s) => ({
            streamingMessage: s.streamingMessage
                ? { ...s.streamingMessage, agent_steps: [...s.streamingMessage.agent_steps, step] }
                : null,
        })),
    finalizeStreaming: (messageId, chunks, agentSteps, mode) =>
        set((s) => ({
            streamingMessage: s.streamingMessage
                ? {
                    ...s.streamingMessage,
                    id: messageId,
                    isStreaming: false,
                    context_chunks: chunks,
                    // The done event is authoritative, including when it says
                    // there were no steps: a one-shot fallback throws its agent
                    // run away, and keeping the live steps would caption the
                    // replacement answer with the discarded run's activity.
                    agent_steps: agentSteps ?? [],
                    mode: mode ?? null,
                }
                : null,
        })),
    streamingFailed: (error) =>
        set((s) => ({
            streamingMessage: s.streamingMessage
                ? { ...s.streamingMessage, isStreaming: false, error }
                : null,
        })),
    clearStreaming: () => set({ streamingMessage: null }),

    pendingAskQuote: null,
    setPendingAskQuote: (quote) => set({ pendingAskQuote: quote }),
}));
