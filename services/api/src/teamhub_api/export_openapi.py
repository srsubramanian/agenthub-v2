"""Print the OpenAPI schema. Used by `make types` to generate web/src/api/generated."""

import json

from teamhub_api.main import app

if __name__ == "__main__":
    print(json.dumps(app.openapi(), indent=2))
