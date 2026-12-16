"""Bundle local lab reports and optional known synthetic dialogue as offline HTML."""
import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import wave

DIALOG = '16ade3a88c0bc3250f0e826e98feaf3d3c4306e15141d9ee739591e91c9b889d'


def bundle(paths, output, demo=None):
    audio = {}
    for sample in demo or []:
        pcm = sample.read_bytes()
        digest = hashlib.sha256(pcm).hexdigest()
        if digest not in (DIALOG, '8596e51a3d394736563a7f9de4146c30aa66b453f23688faac2c240d228387a6'):
            raise ValueError("Expected unmodified synthetic fixture PCM")
        data = io.BytesIO()
        with wave.open(data, 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', ''))
            wav.writeframes(pcm)
        audio[digest] = base64.b64encode(data.getvalue()).decode('ascii')
    reports = []
    for path in paths:
        for report in sorted(path.rglob('report.json')) if path.is_dir() else [path]:
            obj = json.loads(report.read_text(encoding='utf-8-sig'))
            if obj.get('schema') != 1 or not isinstance(obj.get('runs'), list):
                raise ValueError(f'Expected lab report v1 in {report}')
            reports.append(['/'.join(report.resolve().parts[-3:-1]), obj])
    payload = json.dumps([reports, audio], ensure_ascii=False, allow_nan=False).replace('<', r'\u003c')
    template = Path(__file__).with_name('index.html').read_text(encoding='utf8')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(template.replace('[[],{}]/*payload*/', payload), encoding='utf8')
    print(f'{output}: {len(reports)} reports')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reports', nargs='*', type=Path)
    parser.add_argument('--out', type=Path, default=Path('out/lab_ui/index.html'))
    parser.add_argument('--demo-pcm', type=Path, action='append')
    args = parser.parse_args()
    bundle(args.reports, args.out, args.demo_pcm)
