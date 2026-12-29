"""The papers' PDF files: private storage that only Paperstack can read.

Works with Cloudflare R2 and anything else that speaks S3. It is off until the
``FILES_*`` settings are filled in; ``paper_files()`` returns None until then.
"""

from app.modules.files.bucket import (
    Bucket,
    FileMissingError,
    FileStorageError,
    paper_files,
)

__all__ = ["Bucket", "FileMissingError", "FileStorageError", "paper_files"]
