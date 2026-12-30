"""Target environments: a folder with a Compose file and a scenarios folder."""

from dataclasses import dataclass
from pathlib import Path

from failfence.paths import short_path
from failfence.scenario import load_scenario_file

COMPOSE_NAMES = ("compose.yml", "docker-compose.yml")
SAMPLE_APP = "sample-app"


class TargetError(ValueError):
    """A folder is not a usable target environment."""


@dataclass(frozen=True)
class TargetEnvironment:
    name: str
    compose_file: Path
    scenarios_dir: Path

    def scenario_paths(self) -> dict[str, Path]:
        """Map scenario ids to files."""
        return {load_scenario_file(p).id: p for p in sorted(self.scenarios_dir.glob("*.yaml"))}


def load_target(folder: Path) -> TargetEnvironment:
    compose_file = next((folder / n for n in COMPOSE_NAMES if (folder / n).is_file()), None)
    if compose_file is None or not (folder / "scenarios").is_dir():
        raise TargetError(f"{folder} needs a compose.yml and a scenarios folder")
    # The project folder itself is the sample application.
    return TargetEnvironment(folder.name or SAMPLE_APP, short_path(compose_file), folder / "scenarios")


def load_targets(folders: list[Path]) -> list[TargetEnvironment]:
    """Load targets, refusing names or scenario ids that would be ambiguous."""
    targets = [load_target(folder) for folder in folders]
    names = [target.name for target in targets]
    ids = [scenario_id for target in targets for scenario_id in target.scenario_paths()]
    for kind, values in (("target name", names), ("scenario id", ids)):
        if repeated := sorted({value for value in values if values.count(value) > 1}):
            raise TargetError(f"{kind} used more than once: {', '.join(repeated)}")
    return targets


def default_folders() -> list[Path]:
    """The sample application, and every evaluation target."""
    return [Path("."), *sorted(path.parent for path in Path("evaluation").glob("*/scenarios"))]
