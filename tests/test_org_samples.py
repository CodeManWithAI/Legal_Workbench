import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from caseaxis.annotations import fixtures

from tests.organization_samples import material


def test_annotations(monkeypatch):
    from caseaxis import annotations

    with TemporaryDirectory(dir=annotations.ROOT / ".local") as folder_name:
        tmp_path = Path(folder_name)
        monkeypatch.setattr(annotations, "ROOT", tmp_path)
        folder = tmp_path / ".local" / "organization-samples"
        folder.mkdir(parents=True)
        docs = list(material())
        keys = [sha256(raw).hexdigest() for _, raw, _ in docs]
        assert len(docs) == 10 and keys[-1] == keys[-3]
        (folder / "manifest.json").write_text(
            json.dumps([{"sha256": keys[0], "units": docs[0][2]}]), encoding="utf8"
        )
        assert len(fixtures(keys[0])) == 3 and not fixtures(keys[1])
