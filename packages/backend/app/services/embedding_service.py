"""Turns text into vectors, for search. OpenCode Go serves the model.

Every passage in the database was embedded with this model at this length, so
changing either means indexing every paper again.
"""

import httpx

from app.core.config import settings
from app.services.exceptions import EmbeddingError

_EMBED_URL = "https://opencode.ai/inference/go/openai/v1/embeddings"


class EmbeddingService:
    MODEL = "qwen3-embedding-8b"
    DIMENSIONS = 1024
    BATCH_SIZE = 128

    def __init__(self, http_client: httpx.AsyncClient | None = None):
        self._client = http_client

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """One vector for each text, in the same order.

        Raises EmbeddingError if it fails, or if the server has no key.
        """
        if not settings.OPENCODE_API_KEY:
            raise EmbeddingError("OPENCODE_API_KEY is not configured")

        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.BATCH_SIZE):
            batch = texts[i : i + self.BATCH_SIZE]
            data = await self._post(
                {"model": self.MODEL, "input": batch, "dimensions": self.DIMENSIONS}
            )
            for item in sorted(data["data"], key=lambda x: x["index"]):
                vector = item["embedding"]
                if len(vector) != self.DIMENSIONS:
                    raise EmbeddingError(
                        f"Expected {self.DIMENSIONS}-dim embedding, got {len(vector)}"
                    )
                vectors.append(vector)
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([text]))[0]

    async def _post(self, payload: dict) -> dict:
        try:
            if self._client:
                return await self._post_with(self._client, payload)
            async with httpx.AsyncClient(timeout=60.0) as client:
                return await self._post_with(client, payload)
        except httpx.HTTPStatusError as exc:
            raise EmbeddingError(
                f"OpenCode embedding API returned {exc.response.status_code}: "
                f"{exc.response.text[:300]}"
            ) from exc
        except httpx.TimeoutException as exc:
            raise EmbeddingError("OpenCode embedding API timed out") from exc
        except httpx.HTTPError as exc:
            # Couldn't connect, or the connection broke. Callers know only
            # EmbeddingError.
            raise EmbeddingError(f"OpenCode embedding request failed: {exc}") from exc

    @staticmethod
    async def _post_with(client: httpx.AsyncClient, payload: dict) -> dict:
        response = await client.post(
            _EMBED_URL,
            headers={"Authorization": f"Bearer {settings.OPENCODE_API_KEY}"},
            json=payload,
        )
        response.raise_for_status()
        return response.json()
