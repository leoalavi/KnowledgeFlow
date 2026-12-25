"""Write the public contracts to docs/contracts. A unit test fails when they are out of date."""

import json
from pathlib import Path
from typing import Any, cast

from knowledgeflow.api.app import create_app
from knowledgeflow.config import Environment, Settings
from knowledgeflow.processing.result import ProcessingResult

CONTRACTS = Path(__file__).parent.parent / "docs" / "contracts"


def contracts() -> dict[str, dict[str, Any]]:
    nowhere = "http://unused.invalid"
    settings = Settings(
        environment=Environment.LOCAL,
        dynamodb_endpoint_url=nowhere,
        s3_endpoint_url=nowhere,
        sqs_endpoint_url=nowhere,
    )
    unused = cast(Any, None)  # Building the schema touches no external service.
    app = create_app(settings, unused, unused, unused, unused)
    return {
        "result.v1.schema.json": ProcessingResult.model_json_schema(mode="serialization"),
        "openapi.json": app.openapi(),
    }


def render(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    CONTRACTS.mkdir(parents=True, exist_ok=True)
    for name, document in contracts().items():
        (CONTRACTS / name).write_text(render(document))
        print(f"wrote docs/contracts/{name}")
