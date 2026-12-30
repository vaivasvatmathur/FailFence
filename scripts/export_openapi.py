"""Write the API description that the dashboard's TypeScript types are generated from.

Run this after changing the API, then `npm run types` in frontend/.
"""

import json
import tempfile
from pathlib import Path

from failfence.api import Settings, create_app

OUTPUT = Path(__file__).parents[1] / "frontend" / "openapi.json"


def describe_api() -> str:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        app = create_app(
            Settings(
                compose_file=root / "docker-compose.yml",
                scenarios_dir=root,
                triage_file=root / "triage.yaml",
                database=root / "history.db",
                dashboard_dir=root / "missing",
            )
        )
        return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(describe_api(), encoding="utf-8", newline="\n")
