"""Write the API schema that the TypeScript client is generated from.

CI runs this and fails if the committed schema is out of date. Run it, and
regenerate the client, with `pnpm generate:api` from the repo root.
"""

import json
from pathlib import Path

from app.main import app

SCHEMA_PATH = Path(__file__).parents[2] / "api-client" / "openapi.json"


def main() -> None:
    schema = json.dumps(app.openapi(), indent=2, ensure_ascii=False)
    SCHEMA_PATH.write_text(schema + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
