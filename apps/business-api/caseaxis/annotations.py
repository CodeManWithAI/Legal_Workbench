import json

from .runtime import ROOT


def fixtures(sha):
    path = ROOT / ".local" / "organization-samples" / "manifest.json"
    if not path.is_file():
        return []
    return next(
        (entry["units"] for entry in json.loads(path.read_text("utf8")) if entry["sha256"] == sha),
        [],
    )
