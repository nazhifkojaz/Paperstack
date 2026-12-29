"""Read a PDF in a process of its own.

Reading blocks for seconds and can take around 1 GB of memory for a long paper,
which Python doesn't give back. In a separate process it can't freeze anything
else, the memory is freed when it ends, and a PDF that crashes the parser or
runs out of memory fails alone.
"""

# pyright: strict

import asyncio
import sys
import tempfile
from pathlib import Path

from app.core.config import settings
from app.services.exceptions import TextExtractionError
from app.services.extractors.base import ExtractedDocument

TIMEOUT_SECONDS = 300

# One PDF at a time: two long papers together don't fit in the worker's memory.
_one_at_a_time = asyncio.Lock()


async def extract_in_own_process(pdf_path: Path) -> ExtractedDocument:
    async with _one_at_a_time:
        with tempfile.TemporaryDirectory() as folder:
            result_path = Path(folder) / "document.json"
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "app.services.extractors.isolated",
                settings.EXTRACTION_BACKEND,
                str(pdf_path),
                str(result_path),
            )
            try:
                async with asyncio.timeout(TIMEOUT_SECONDS):
                    exit_code = await process.wait()
            except TimeoutError as exc:
                raise TextExtractionError(
                    "This PDF took too long to read, so it was skipped."
                ) from exc
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()

            if exit_code < 0:  # killed by a signal, in practice for its memory
                raise TextExtractionError(
                    "This PDF is too large or complex to read (out of memory)."
                )
            if exit_code != 0:
                raise TextExtractionError("This PDF could not be read.")
            return ExtractedDocument.model_validate_json(result_path.read_bytes())


def _main(backend: str, pdf_path: str, result_path: str) -> None:
    from app.services.extractors import get_extractor

    # If the container runs out of memory, end this process and not the worker.
    oom_score = Path("/proc/self/oom_score_adj")
    if oom_score.exists():
        oom_score.write_text("1000")

    document = get_extractor(backend).extract(Path(pdf_path).read_bytes())
    Path(result_path).write_text(document.model_dump_json(), encoding="utf-8")


if __name__ == "__main__":
    _main(*sys.argv[1:])
