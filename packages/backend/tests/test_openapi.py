"""The API schema is the contract the TypeScript client is generated from."""

from collections import Counter

from app.main import app


def test_operation_ids_are_unique():
    """Two endpoints with one name would collide in the generated client."""
    ids = Counter(
        operation["operationId"]
        for path in app.openapi()["paths"].values()
        for operation in path.values()
    )

    assert [name for name, count in ids.items() if count > 1] == []
