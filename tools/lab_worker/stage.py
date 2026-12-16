from pathlib import Path
import json
import shutil

# Stage only the Q4 model manifest and the two generated SAPI examples.
source = Path("/mnt/d/Compute/work/oi-files")
for entry in json.loads(Path("baseline/models/manifest.json").read_text())["files"]:
    target = Path("models") / entry["path"]
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / target.name, target)
Path("fixtures").mkdir(exist_ok=True)
for name in ("01_single_speaker_talk", "02_two_speaker_dialog"):
    for suffix in (".pcm", ".ref.json"):
        shutil.copyfile(source / (name + suffix), Path("fixtures") / (name + suffix))
