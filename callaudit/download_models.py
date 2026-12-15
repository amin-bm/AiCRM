# -*- coding: utf-8 -*-
"""بررسی/دانلود مدل‌های لوکال تحلیل مکالمه — مستقل از جنگو اجرا می‌شود.

کاربرد / Usage:
    python callaudit\download_models.py            # فقط بررسی وضعیت مدل‌های موجود
    python callaudit\download_models.py --pyannote HF_TOKEN
        # دانلود مدل تفکیک گوینده pyannote در کش محلی
        # (مدل‌های گیت‌دار هستند: ابتدا در hf.co باید accepting شرایط را بزنید)

مدل‌ها همه زیر CALLAUDIT_MODELS_DIR (پیش‌فرض D:\\ollama\\models) می‌نشینند:
    faster-whisper-large-v3/     — گفتار به متن (faster-whisper)
    speechbrain/spkrec-ecapa-voxceleb/  — امضای گوینده (پشتیبان تفکیک)
    pyannote/hub/                — کش HF مدل pyannote (تفکیک اصلی)
"""
import argparse
import os
import sys
from pathlib import Path

MODELS_DIR = Path(os.environ.get('CALLAUDIT_MODELS_DIR', r'D:\ollama\models'))
WHISPER_DIR = MODELS_DIR / 'faster-whisper-large-v3'
ECAPA_DIR = MODELS_DIR / 'speechbrain' / 'spkrec-ecapa-voxceleb'
PYANNOTE_DIR = MODELS_DIR / 'pyannote'


def dir_size_mb(path: Path) -> float:
    total = 0
    for p in path.rglob('*'):
        if p.is_file():
            total += p.stat().st_size
    return round(total / 1024 / 1024, 1)


def check_dir(path: Path, required: list[str], label: str) -> bool:
    missing = [r for r in required if not list(path.rglob(r))]
    if path.is_dir() and not missing:
        print(f'[OK]      {label}: {path} ({dir_size_mb(path)} MB)')
        return True
    print(f'[MISSING] {label}: {path}' + (f' — ناقص: {", ".join(missing)}' if missing else ''))
    return False


def download_pyannote(token: str) -> None:
    from huggingface_hub import snapshot_download

    os.environ['HF_HOME'] = str(PYANNOTE_DIR / 'hub')
    os.environ['HF_TOKEN'] = token
    repos = [
        'pyannote/speaker-diarization-3.1',
        'pyannote/segmentation-3.0',
        'pyannote/wespeaker-voxceleb-resnet34-lm',
    ]
    for repo in repos:
        print(f'در حال دانلود {repo} …')
        snapshot_download(repo, token=token)
        print(f'[OK]      {repo}')
    print('pyannote در کش محلی آماده است. اگر خطای gatedModelError گرفتید،'
          ' ابتدا در hf.co هر سه ریپو را accept کنید.')


def main() -> int:
    parser = argparse.ArgumentParser(description='بررسی/دانلود مدل‌های لوکال تحلیل مکالمه')
    parser.add_argument('--pyannote', metavar='HF_TOKEN', default=None,
                        help='توکن Hugging Face برای دانلود مدل pyannote (گیت‌دار)')
    args = parser.parse_args()

    ok_w = check_dir(WHISPER_DIR, ['model.bin', 'vocabulary.txt', 'config.json'],
                     'faster-whisper large-v3')
    ok_e = check_dir(ECAPA_DIR, ['hyperparams.yaml', 'embedding_model.ckpt_epoch_24.pth'],
                     'SpeechBrain ECAPA-voxceleb')
    ok_p = check_dir(PYANNOTE_DIR / 'hub' / 'models--pyannote--speaker-diarization-3.1',
                     ['*'], 'pyannote speaker-diarization-3.1 (کش HF)')

    if not ok_w:
        print('\nدانلود Whisper (یک‌بار، از HF):')
        print('  python -c "from faster_whisper import WhisperModel; '
              'WhisperModel(\'large-v3\', download_root=r\'' + str(WHISPER_DIR) + '\')"')
    if not ok_e:
        print('\nدانلود ECAPA (یک‌بار):')
        print('  python -c "from speechbrain.inference.speaker import EncoderClassifier as E; '
              'E.from_hparams(source=\'speechbrain/spkrec-ecapa-voxceleb\', '
              'savedir=r\'' + str(ECAPA_DIR) + '\')"')
    if args.pyannote:
        download_pyannote(args.pyannote)
        ok_p = True

    print()
    if ok_w and ok_e:
        print('خط لولهٔ اصلی آماده است (Whisper + ECAPA). pyannote اختیاری است.')
        return 0
    print('برخی مدل‌ها موجود نیستند — دستورات دانلود بالا را اجرا کنید.')
    return 1


if __name__ == '__main__':
    sys.exit(main())
