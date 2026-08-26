import { useMemo } from 'react';
import type { ChatMessage } from '@/api/chat';
import type { StreamingMessage } from '@/stores/chatStore';
import type { ChatMessageProps } from '@/components/chat/ChatMessageList';

export function useChatMessages(
  history: ChatMessage[],
  streamingMessage: StreamingMessage | null,
): ChatMessageProps[] {
  return useMemo(
    () => [
      ...history.filter(
        (message) => !streamingMessage || message.id !== streamingMessage.id,
      ),
      ...(streamingMessage
        ? [
            {
              id: streamingMessage.id,
              role: 'assistant' as const,
              content: streamingMessage.content,
              context_chunks: streamingMessage.isStreaming
                ? null
                : streamingMessage.context_chunks,
              agent_steps:
                streamingMessage.agent_steps.length > 0
                  ? streamingMessage.agent_steps
                  : null,
              mode: streamingMessage.mode,
              isStreaming: streamingMessage.isStreaming,
              error: streamingMessage.error,
            },
          ]
        : []),
    ],
    [history, streamingMessage],
  );
}
