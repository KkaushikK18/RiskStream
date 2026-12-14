"""Read only public summary fields from an independently generated offline report."""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Run(BaseModel):
    model_config = ConfigDict(strict=True)
    version: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,128}$")
    as_of_day: int = Field(ge=0)
    fit_rows: int = Field(gt=0)
    validation_rows: int = Field(gt=0)
    pr_auc: float = Field(ge=0, le=1)


def latest_run(directory: Path, champion: str):
    for path in sorted(directory.glob("*-ieee_cis-retrain-*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf8"))
            fit = data["fit"]
            if (data["dataset"] != "ieee_cis" or fit["champion_version"] != champion
                    or fit["version"] != path.stem):
                continue
            return Run(version=fit["version"], as_of_day=data["window"]["as_of_day"],
                       fit_rows=fit["counts"]["fit_rows"], validation_rows=fit["counts"]["val_rows"],
                       pr_auc=fit["val"]["pr_auc"]).model_dump()
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            continue
    return None
