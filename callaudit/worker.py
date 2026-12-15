# -*- coding: utf-8 -*-
r"""AI Worker تحلیل مکالمه‌های صوتی فروشنده‌ها — کاملاً لوکال.

خط لوله (Pipeline):
  1. صف از PostgreSQL (جدول callaudit_callsession، وضعیت pending)
  2. تبدیل گفتار به متن با faster-whisper (مدل large-v3)
  3. تفکیک گویندگان با pyannote.audio (اگر در دسترس) یا ECAPA/speechbrain (پشتیبان)
  4. تحلیل تطابق با کارتابل/وظیفه توسط Qwen4 روی llama-server (OpenAI API)
  5. نگه‌داری نتیجه در دیتابیس برای نمایش در پنل مدیر

اجرا (با پایتون سراسری که torch/faster-whisper روی آن است):
    C:\Users\Axis.market\AppData\Local\Programs\Python\Python313\python.exe `
        D:\AICRM\AiCRM\callaudit\worker.py --interval 5

گزینه‌ها:
    --once            فقط یک کار را پردازش کن و خارج شو
    --interval N      فاصلهٔ بررسی صف (ثانیه)

تنظیمات از طریق متغیرهای محیطی (CALLAUDIT_*) قابل تغییر است؛
همان نام‌ها در core/settings.py مستند شده‌اند.
"""
import argparse
import json
import os
import signal
import sys
import time
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE_DIR = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

# --- مسیرهای مدل‌های لوکال (پیش‌فرض‌ها همان‌هایی‌اند که settings می‌خواند) ---
MODELS_DIR = Path(os.environ.get('CALLAUDIT_MODELS_DIR', r'D:\ollama\models'))
WHISPER_DIR = Path(os.environ.get('CALLAUDIT_WHISPER_DIR',
                                  str(MODELS_DIR / 'faster-whisper-large-v3')))
PYANNOTE_DIR = Path(os.environ.get('CALLAUDIT_PYANNOTE_DIR',
                                   str(MODELS_DIR / 'pyannote')))
ECAPA_DIR = Path(os.environ.get('CALLAUDIT_ECAPA_DIR',
                                str(MODELS_DIR / 'speechbrain' / 'spkrec-ecapa-voxceleb')))


def _ensure_ecapa_files():
    """فایل‌های ECAPA را با نام‌های دقیق مورد انتظار speechbrain آماده می‌کند.

    speechbrain به‌طور پیش‌فرض از استراتژی SYMLINK استفاده می‌کند که در ویندوز
    بدون دسترسی admin شکست می‌خورد (WinError 1314). با آماده‌سازی beforehand
    فایل‌ها (کپی معمولی + نام‌های جایگزین)، هیچ fetch/symlinkی لازم نمی‌شود.
    """
    import shutil
    if not ECAPA_DIR.exists():
        return
    # ۱) نام‌های جایگزینِ مورد انتظار speechbrain (کپی، نه symlink)
    alts = {'label_encoder.ckpt': 'label_encoder.txt',
            'hyperpyaml.yaml': 'hyperparams.yaml'}
    for dst_name, alt_name in alts.items():
        dst, alt = ECAPA_DIR / dst_name, ECAPA_DIR / alt_name
        if not dst.exists() and alt.exists():
            shutil.copy2(alt, dst)
    # ۲) هر فایل موجودی که در ECAPA_DIR نیست، از کش HF کپی شود
    roots = []
    if os.environ.get('HF_HOME'):
        roots.append(Path(os.environ['HF_HOME']) / 'hub')
    roots.append(Path.home() / '.cache' / 'huggingface' / 'hub')
    for root in roots:
        for snap in sorted(root.glob(
                'models--speechbrain--spkrec-ecapa-voxceleb/snapshots/*')):
            for f in snap.iterdir():
                if f.is_file():
                    dst = ECAPA_DIR / f.name
                    if not dst.exists():
                        shutil.copy2(f, dst)
MEDIA_ROOT = Path(os.environ.get('CALLAUDIT_MEDIA_ROOT', str(BASE_DIR / 'media')))

LLM_URL = os.environ.get('CALLAUDIT_LLM_URL', 'http://127.0.0.1:11435').rstrip('/')
LLM_MODEL = os.environ.get('CALLAUDIT_LLM_MODEL', 'qwen4-local')
# اگر سرور مقصد احراز هویت بخواهد (مثل سرور دستیار Studio که با --api-key-file
# اجرا می‌شود) کلید را از این متغیر محیطی می‌خواند؛ اگر خالی باشد هیچ هدر
# Authorization ارسال نمی‌شود (برای سرور داخلی خودمان که بدون کلید است).
LLM_API_KEY = os.environ.get('CALLAUDIT_LLM_API_KEY', '').strip()
DIARIZE_THRESHOLD = float(os.environ.get('CALLAUDIT_DIARIZE_THRESHOLD', '0.5'))
# کمینهٔ ثانیه‌های صحبت برای اینکه یک خوشه «گویندهٔ واقعی» حساب شود.
# کمتر از این، تقریباً همیشه Artifact خوشه‌بندیِ امبدینگ‌های کوتاه است.
MIN_CLUSTER_TALK = float(os.environ.get('CALLAUDIT_MIN_CLUSTER_TALK', '2.0'))
# دستگاه Whisper: auto (CUDA در صورت وجود، با fallback به CPU) | cuda | cpu
WHISPER_DEVICE = os.environ.get('CALLAUDIT_WHISPER_DEVICE', 'auto').lower()

DB_CONF = dict(
    dbname=os.environ.get('DB_NAME', 'aicrm'),
    user=os.environ.get('DB_USER', 'aicrm'),
    password=os.environ.get('DB_PASSWORD', 'aicrm_local'),
    host=os.environ.get('DB_HOST', '127.0.0.1'),
    port=os.environ.get('DB_PORT', '5432'),
)

STATUS_FILE = HERE / 'worker_status.json'
ALIVE_WINDOW = 180  # ثانیه؛ پنل worker را تا این مدت «زنده» می‌داند
MAX_TRANSCRIPT_CHARS = 60000

STOP = False


def log(msg):
    print(f'[{datetime.now().strftime("%H:%M:%S")}] {msg}', flush=True)


def _stop(*_):
    global STOP
    STOP = True


# ------------------------------------------------------------------ وضعیت

def write_status(**extra):
    data = {
        'pid': os.getpid(),
        'started_at': _started_at,
        'last_beat': datetime.now().isoformat(timespec='seconds'),
    }
    data.update(extra)
    try:
        STATUS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                               encoding='utf-8')
    except OSError:
        pass


_started_at = datetime.now().isoformat(timespec='seconds')


# ------------------------------------------------------------------ دیتابیس

def connect_db():
    import psycopg
    from psycopg.rows import dict_row
    conn = psycopg.connect(row_factory=dict_row, **DB_CONF)
    return conn


CLAIM_SQL = """
WITH j AS (
    SELECT id FROM callaudit_callsession
     WHERE status = 'pending'
     ORDER BY id
     FOR UPDATE SKIP LOCKED
     LIMIT 1
)
UPDATE callaudit_callsession s
   SET status = 'processing', updated_at = NOW()
  FROM j
 WHERE s.id = j.id
RETURNING s.id, s.title, s.audio, s.member_id, s.deal_id, s.task_id,
          s.tenant_id, s.context_snapshot, s.transcript
"""

FINISH_SQL = """
UPDATE callaudit_callsession
   SET status = %(status)s, transcript = %(transcript)s, segments = %(segments)s,
       analysis = %(analysis)s, analysis_data = %(analysis_data)s,
       verdict = %(verdict)s, pipeline_info = %(pipeline_info)s,
       error_message = %(error_message)s, updated_at = NOW()
 WHERE id = %(id)s
"""


def claim_job(conn):
    with conn.cursor() as cur:
        cur.execute(CLAIM_SQL)
        row = cur.fetchone()
        conn.commit()
    return row


def finish_job(conn, job, *, status, transcript='', segments=None, analysis='',
               analysis_data=None, verdict='unknown', pipeline_info=None,
               error_message=''):
    with conn.cursor() as cur:
        cur.execute(FINISH_SQL, {
            'id': job['id'], 'status': status,
            'transcript': transcript,
            'segments': json.dumps(segments or [], ensure_ascii=False),
            'analysis': analysis,
            'analysis_data': json.dumps(analysis_data or {}, ensure_ascii=False),
            'verdict': verdict,
            'pipeline_info': json.dumps(pipeline_info or {}, ensure_ascii=False),
            'error_message': error_message,
        })
    conn.commit()


# ------------------------------------------------------------------ STT

def _patch_av_open():
    """سازگاری faster-whisper 1.2.1 با PyAV جدید.

    faster-whisper فراخوانی av.open(..., metadata_errors='ignore') را پشتیبانی می‌کند،
    اما در PyAV>=19 این کلیدواژه حذف شده است. برای پرهیز از دست‌کاری نسخهٔ
    پکیج‌ها (torchaudio/torchcodec)، اینجا av.open را مهار می‌کنیم تا در صورت
    خطای TypeError، بدون آن کلیدواژه دوباره امتحان شود.
    """
    try:
        import av
    except ImportError:
        return
    orig = av.open
    if getattr(orig, '_callaudit_patched', False):
        return

    def _open(file, mode='r', *args, **kwargs):
        try:
            return orig(file, mode, *args, **kwargs)
        except TypeError:
            kwargs.pop('metadata_errors', None)
            return orig(file, mode, *args, **kwargs)

    _open._callaudit_patched = True
    av.open = _open


class Transcriber:
    """faster-whisper با مدل لوکال large-v3 (GPU در صورت وجود)."""

    def __init__(self):
        _patch_av_open()
        from faster_whisper import WhisperModel
        device = WHISPER_DEVICE
        if device == 'auto':
            try:
                import ctranslate2
                device = 'cuda' if ctranslate2.get_cuda_device_count() > 0 else 'cpu'
            except Exception:  # noqa: BLE001
                device = 'cpu'
        self.device = device
        self.compute_type = 'float16' if device == 'cuda' else 'int8'
        try:
            self.model = WhisperModel(str(WHISPER_DIR), device=self.device,
                                      compute_type=self.compute_type)
        except Exception as exc:  # noqa: BLE001
            if device != 'cpu':
                log(f'خطای بارگذاری Whisper روی GPU ({exc}) — سوئیچ به CPU (int8).')
                self.device, self.compute_type = 'cpu', 'int8'
                self.model = WhisperModel(str(WHISPER_DIR), device='cpu',
                                          compute_type='int8')
            else:
                raise

    def transcribe(self, audio_path):
        try:
            return self._run(audio_path)
        except RuntimeError as exc:
            # نمونه: نبود cublas64_12.dll یا کمبود VRAM هنگام encode
            if self.device != 'cpu':
                log(f'خطای Whisper روی GPU ({exc}) — مقداردهی مجدد با CPU.')
                from faster_whisper import WhisperModel
                self.device, self.compute_type = 'cpu', 'int8'
                self.model = WhisperModel(str(WHISPER_DIR), device='cpu',
                                          compute_type='int8')
                return self._run(audio_path)
            raise

    def _run(self, audio_path):
        segments, info = self.model.transcribe(
            str(audio_path), language=None, beam_size=5,
            vad_filter=True, condition_on_previous_text=False)
        out = []
        for s in segments:
            out.append({'start': round(float(s.start), 2),
                        'end': round(float(s.end), 2),
                        'text': s.text.strip()})
        return out, {'language': info.language,
                     'language_probability': round(float(info.language_probability), 3),
                     'duration': round(float(info.duration), 1),
                     'device': self.device}


_stt = None


def get_transcriber():
    global _stt
    if _stt is None:
        if not WHISPER_DIR.exists():
            raise RuntimeError(
                f'مدل Whisper پیدا نشد: {WHISPER_DIR} — '
                f'ابتدا «python callaudit\\download_models.py» را اجرا کنید.')
        log('در حال بارگذاری faster-whisper large-v3 …')
        _stt = Transcriber()
        log(f'Whisper آماده (device={_stt.device}).')
    return _stt


# ------------------------------------------------------------------ تفکیک گوینده

def _load_audio_16k(path):
    """تنسور ۱۶kHz تک‌کاناله — با PyAV (مانند Whisper) بدون نیاز به FFmpeg DLL/torchcodec."""
    import numpy as np
    import torch
    try:
        _patch_av_open()
        from faster_whisper.audio import decode_audio
        arr = np.asarray(decode_audio(str(path), sampling_rate=16000), dtype=np.float32)
        return torch.from_numpy(arr[np.newaxis, :])
    except Exception:  # noqa: BLE001
        import torchaudio
        wav, sr = torchaudio.load(str(path))
        if wav.shape[0] > 1:
            wav = wav.mean(0, keepdim=True)
        if sr != 16000:
            wav = torchaudio.transforms.Resample(sr, 16000)(wav)
        return wav


class Diarizer:
    """تفکیک گویندگان: pyannote (اصلی) → ECAPA+خوشه‌بندی (پشتیبان) → بدون تفکیک."""

    def __init__(self):
        self.backend = 'none'
        self._pipe = None
        self._ecapa = None
        self._setup()

    def _setup(self):
        # ۱) pyannote — فقط اگر کش محلی کامل باشد (توکن HF لازم دارد؛
        #    download_models.py آن را با HF_HOME=…\pyannote\hub آماده می‌کند)
        hf_home = PYANNOTE_DIR / 'hub'
        cache_ok = (hf_home / 'models--pyannote--speaker-diarization-3.1').exists()
        if cache_ok:
            try:
                os.environ['HF_HOME'] = str(hf_home)
                os.environ['HF_HUB_OFFLINE'] = '1'
                from pyannote.audio import Pipeline
                import torch
                self._pipe = Pipeline.from_pretrained(
                    'pyannote/speaker-diarization-3.1')
                self._pipe.to(torch.device('cpu'))
                self.backend = 'pyannote'
                log('Diarizer: pyannote/speaker-diarization-3.1 (محلی).')
                return
            except Exception as exc:  # noqa: BLE001
                log(f'pyannote بارگذاری نشد ({exc}) — استفاده از پشتیبان.')
                self._pipe = None
        # ۲) ECAPA (speechbrain) — بدون گیت، همیشه در دسترس بعد از دانلود
        if ECAPA_DIR.exists():
            try:
                _ensure_ecapa_files()
                from speechbrain.inference.speaker import EncoderClassifier
                self._ecapa = EncoderClassifier.from_hparams(
                    source=str(ECAPA_DIR), savedir=str(ECAPA_DIR),
                    run_opts={'device': 'cpu'})
                self.backend = 'ecapa'
                log('Diarizer: ECAPA-voxceleb + خوشه‌بندی (پشتیبان).')
                return
            except Exception as exc:  # noqa: BLE001
                log(f'ECAPA بارگذاری نشد ({exc}).')
        log('Diarizer: بدون تفکیک گوینده (پشتیبان در دسترس نیست).')

    # ---------------------------------------------------------- pyannote
    def _pyannote_turns(self, audio_path):
        output = self._pipe(str(audio_path))
        annot = output
        if hasattr(output, 'exclude_overlap'):
            try:
                annot = output.exclude_overlap()
            except Exception:  # noqa: BLE001
                annot = output
        turns = []
        for item in annot.itertracks(yield_label=True):
            if len(item) == 3:
                seg, _mid, spk = item
            else:
                track, spk = item
                seg = track
            turns.append((float(seg.start), float(seg.end), str(spk)))
        return turns

    # ---------------------------------------------------------- ECAPA
    def _ecapa_label(self, segments, audio_path):
        import numpy as np
        import torch
        from sklearn.cluster import AgglomerativeClustering
        wav = _load_audio_16k(audio_path)
        emb_list, idx_list = [], []
        with torch.no_grad():
            for i, s in enumerate(segments):
                if s['end'] - s['start'] < 0.3:
                    continue
                a = int(max(0, s['start']) * 16000)
                b = int(min(s['end'], wav.shape[1] / 16000) * 16000)
                chunk = wav[:, a:b]
                if chunk.shape[1] < 1600:
                    continue
                emb = self._ecapa.encode_batch(chunk)
                emb = torch.nn.functional.normalize(emb, dim=-1)
                emb_list.append(emb.squeeze(0).cpu().numpy())
                idx_list.append(i)
        labels = {}
        if emb_list:
            X = np.vstack(emb_list)
            if len(X) == 1:
                cluster_of = {0: 0}
            else:
                model = AgglomerativeClustering(
                    n_clusters=None, distance_threshold=DIARIZE_THRESHOLD,
                    metric='cosine', linkage='average')
                cluster_of = dict(enumerate(model.fit_predict(X)))
                cluster_of = self._merge_tiny_clusters(X, idx_list, segments, cluster_of)
            for pos, seg_i in enumerate(idx_list):
                labels[seg_i] = f'SPK{cluster_of[pos]}'
        # قطعه‌های کوتاه → گویندهٔ نزدیک‌ترین قطعهٔ برچسب‌دار
        if labels:
            labeled_idx = sorted(labels)
            for i, s in enumerate(segments):
                if i in labels:
                    continue
                mid = (s['start'] + s['end']) / 2
                nearest = min(labeled_idx,
                              key=lambda j: min(abs(mid - segments[j]['start']),
                                                abs(mid - segments[j]['end'])))
                labels[i] = labels[nearest]
        return labels

    @staticmethod
    def _merge_tiny_clusters(X, idx_list, segments, cluster_of):
        """خوشه‌های کم‌صحبت را در نزدیک‌ترین خوشهٔ معتبر ادغام می‌کند.

        امبدینگ قطعاتِ کوتاهِ صوتِ تلفنی پرنویز است و یک گویندهٔ واقعی
        ممکن است به چند خوشهٔ پراکنده بشکند (در تست واقعی: ۷ خوشه برای یک
        تماسِ دو نفره!). خوشه‌ای با کمتر از MIN_CLUSTER_TALK ثانیه صحبت
        تقریباً همیشه Artifact خوشه‌بندی است، نه شرکت‌کنندهٔ مکالمه؛
        قطعاتش به نزدیک‌ترین خوشه (بر اساس مرکز ثقل کسینوسی) منتقل می‌شوند.
        اگر همهٔ خوشه‌ها کوچک باشند، ساختار دست‌نخورده می‌ماند.
        """
        import numpy as np
        cluster_of = dict(cluster_of)
        n0 = len(set(cluster_of.values()))

        def _talk():
            t = {}
            for pos, seg_i in enumerate(idx_list):
                c = cluster_of[pos]
                t[c] = t.get(c, 0.0) + max(0.0,
                                           segments[seg_i]['end'] - segments[seg_i]['start'])
            return t

        def _cents():
            out = {}
            for c in set(cluster_of.values()):
                rows = X[[p for p in range(len(X)) if cluster_of[p] == c]]
                v = rows.mean(axis=0)
                n = float(np.linalg.norm(v))
                out[c] = v / n if n > 0 else v
            return out

        while len(set(cluster_of.values())) > 1:
            talk = _talk()
            tiny = [c for c, t in talk.items() if t < MIN_CLUSTER_TALK]
            if not tiny or len(tiny) == len(talk):
                break  # همهٔ خوشه‌ها کوچک‌اند → ادغام نکنیم
            cents = _cents()
            c0 = min(tiny, key=lambda c: talk[c])
            target = min((o for o in cents if o != c0),
                         key=lambda o: 1.0 - float(cents[c0] @ cents[o]))
            for pos in cluster_of:
                if cluster_of[pos] == c0:
                    cluster_of[pos] = target
        n1 = len(set(cluster_of.values()))
        if n1 != n0:
            log(f'Diarizer: ادغام خوشه‌های کم‌صحبت: {n0} → {n1} گوینده.')
        return cluster_of

    # ---------------------------------------------------------- API
    def label(self, segments, audio_path):
        """برچسب گوینده به هر قطعه اضافه می‌کند؛ (segments, info) برمی‌گرداند."""
        info = {'backend': self.backend}
        if not segments:
            return segments, info
        raw_labels = None
        if self.backend == 'pyannote':
            try:
                turns = self._pyannote_turns(audio_path)
                raw_labels = {}
                for i, s in enumerate(segments):
                    mid = (s['start'] + s['end']) / 2
                    best, best_ov = None, 0.0
                    for a, b, spk in turns:
                        ov = min(s['end'], b) - max(s['start'], a)
                        if ov > best_ov:
                            best, best_ov = spk, ov
                    raw_labels[i] = best or 'نامشخص'
            except Exception as exc:  # noqa: BLE001
                log(f'pyannote خطا داد ({exc}) — بدون برچسب ادامه می‌دهیم.')
        elif self.backend == 'ecapa':
            try:
                raw_labels = self._ecapa_label(segments, audio_path)
            except Exception as exc:  # noqa: BLE001
                log(f'ECAPA خطا داد ({exc}).')
        if not raw_labels:
            for s in segments:
                s['speaker'] = None
            info['speakers'] = 0
            return segments, info
        # نام‌گذاری منظم گویندگان به ترتیب اولین حضور + آمار زمان صحبت
        order, stats = {}, {}
        for i, s in enumerate(segments):
            spk = raw_labels.get(i)
            if spk is None:
                s['speaker'] = None
                continue
            if spk not in order:
                order[spk] = f'گویندهٔ {len(order) + 1}'
            s['speaker'] = order[spk]
            stats[order[spk]] = stats.get(order[spk], 0) + (s['end'] - s['start'])
        info['speakers'] = len(order)
        info['talk_seconds'] = {k: round(v, 1) for k, v in stats.items()}
        return segments, info


_diar = None


def get_diarizer():
    global _diar
    if _diar is None:
        _diar = Diarizer()
    return _diar


# ------------------------------------------------------------------ قالب متن مکالمه

def _ts(sec):
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f'{h:02d}:{m:02d}:{s:02d}'


def format_transcript(segments, talk_stats=None, member_name=None):
    lines = []
    for s in segments:
        spk = s.get('speaker') or 'گویندهٔ نامشخص'
        lines.append(f'[{spk} | {_ts(s["start"])} → {_ts(s["end"])}] {s["text"]}')
    text = '\n'.join(lines)
    if len(text) > MAX_TRANSCRIPT_CHARS:
        head = text[:MAX_TRANSCRIPT_CHARS - 200]
        text = head + '\n\n…[بخشی از میانیِ مکالمه برای جا شدن در پنجرهٔ متن حذف شد]…\n' \
            + text[-150:]
    header = ''
    if talk_stats:
        parts = [f'{k}: {int(v // 60)} دقیقه و {int(v % 60)} ثانیه'
                 for k, v in talk_stats.items()]
        header = 'آمار زمان صحبت گویندگان: ' + '، '.join(parts)
    if member_name:
        header += (('\n' if header else '') +
                   f'نام فروشندهٔ پرونده: {member_name} — تشخیص بده کدام گوینده اوست.')
    if header:
        text = header + '\n\n' + text
    return text


# ------------------------------------------------------------------ LLM (Qwen4 لوکال)

SYSTEM_PROMPT = (
    'تو یک تحلیل‌گر ارشد مکالمات فروش در یک سامانه CRM فارسی هستی. '
    'duties تو: متن پیاده‌سازی‌شدهٔ یک مکالمهٔ تلفنی/آنلاین فروشنده با مشتری را با '
    'اطلاعات کارتابل (پرونده فروش) و وظایف محوّلهٔ او مقایسه کنی و بررسی کنی آيا '
    'فروشنده دقیقاً همان چيزهایی را انجام داده و گفته که در کارتابل/وظیفه مقرر بوده. '
    'قواعد: ۱) فقط بر اساس متن مکالمه و اطلاعات کارتابل قضاوت کن و از خود چیزی '
    'نساز. ۲) اگر کارتابل/وظیفه‌ای متصل نیست یا اطلاعات ناقص است، verdict را '
    '"unknown" بگذار و در summary توضیح بده. ۳) پاسخ فقط و فقط یک JSON معتبر باشد، '
    'بدون هیچ متن اضافه. '
    'اسکیمای خروجی:\n'
    '{"verdict": "match" | "partial" | "mismatch", '
    '"score": عدد 0 تا 100, '
    '"summary": "خلاصهٔ ۲ تا ۴ جمله‌ای فارسی", '
    '"aligned_points": ["مواردی که در مکالمه رعایت/انجام شده"], '
    '"discrepancies": ["موارد مغایر یا ناقص نسبت به مقررات"], '
    '"unfulfilled_instructions": ["دستورالعمل‌هایی که انجام نشده"], '
    '"seller_claims": ["ادعاها یا قول‌هایی که فروشنده در مکالمه داده"], '
    '"recommendation": "توصیهٔ کوتاه به مدیر فروش"}'
)

USER_TEMPLATE = """## اطلاعات کارتابل (پرونده‌ای که فروشنده باید روی آن کار می‌کرد)
{deal_block}

## وظایف مرتبط با این کارتابل
{task_block}

## متن پیاده‌سازی‌شدهٔ مکالمه (با تفکیک گویندگان)
{transcript}

## اطلاعات مکالمه
{meta}

حالا مقایسه را انجام بده و فقط JSON معتبر مطابق اسکیمای داده‌شده برگردان."""


def _fmt_deal(deal):
    if not deal:
        return 'کارتابلی به این مکالمه متصل نیست.'
    bits = [f'عنوان: {deal.get("title", "")}']
    if deal.get('stage'):
        bits.append(f'مرحله: {deal["stage"]}')
    if deal.get('value'):
        bits.append(f'ارزش: {deal["value"]} تومان')
    if deal.get('contact'):
        bits.append(f'مشتری: {deal["contact"]}')
    if deal.get('expected_close'):
        bits.append(f'تاریخ بستن مورد انتظار: {deal["expected_close"]}')
    if deal.get('notes'):
        bits.append(f'یادداشت‌های کارتابل: {deal["notes"]}')
    return '\n'.join(bits)


def _fmt_task(task):
    if not task:
        return 'وظیفه‌ای متصل نیست.'
    done = 'انجام‌شده' if task.get('done') else 'انجام‌نشده'
    bits = [f'- {task.get("title", "")} (وضعیت: {done})']
    if task.get('due_date'):
        bits.append(f'  مهلت: {task["due_date"]}')
    if task.get('priority'):
        bits.append(f'  اولویت: {task["priority"]}')
    for c in task.get('comments') or []:
        if isinstance(c, dict):
            bits.append(f"  نظر {c.get('author', '')}: {c.get('body', '')}")
        else:
            bits.append(f'  نظر: {c}')
    return '\n'.join(bits)


def _extract_json(text):
    """استخراج محکم JSON از خروجی مدل (حذف fence و متن اطراف)."""
    text = (text or '').strip()
    if text.startswith('```'):
        text = text.split('\n', 1)[-1]
        if text.rstrip().endswith('```'):
            text = text.rstrip()[:-3]
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        pass
    start, end = text.find('{'), text.rfind('}')
    if start != -1 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError('پاسخ مدل JSON معتبر نیست.')


def _llm_chat(messages, temperature=0.1, max_tokens=2500, timeout=900):
    body = json.dumps({
        'model': LLM_MODEL,
        'messages': messages,
        'temperature': temperature,
        'max_tokens': max_tokens,
        'stream': False,
        # Qwen4 مدل تفکر (reasoning) است؛ برای تحلیل ساختاریافته JSON،
        # خاموش‌کردن آن خروجی را ~۱۰ برابر سریع‌تر می‌کند (تست‌شده).
        'chat_template_kwargs': {'enable_thinking': False},
    }).encode('utf-8')
    headers = {'Content-Type': 'application/json'}
    if LLM_API_KEY:
        headers['Authorization'] = f'Bearer {LLM_API_KEY}'
    req = urllib.request.Request(
        f'{LLM_URL}/v1/chat/completions', data=body,
        headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode('utf-8'))
    return data['choices'][0]['message']['content']


def analyze_with_llm(context, transcript, meta):
    user = USER_TEMPLATE.format(
        deal_block=_fmt_deal(context.get('deal')),
        task_block=_fmt_task(context.get('task')),
        transcript=transcript,
        meta=meta,
    )
    messages = [{'role': 'system', 'content': SYSTEM_PROMPT},
                {'role': 'user', 'content': user}]
    t0 = time.time()
    try:
        raw = _llm_chat(messages)
    except Exception as exc:  # یک بار تلاش دوباره با تأکید بیشتر
        log(f'خطای LLM ({exc}) — تلاش دوباره…')
        messages.append({'role': 'assistant',
                         'content': 'متوجه شدم؛ این بار فقط JSON معتبر می‌دهم.'})
        messages.append({'role': 'user',
                         'content': 'خروجی قبلی نامعتبر بود. فقط و فقط JSON معتبر برگردان.'})
        raw = _llm_chat(messages)
    seconds = round(time.time() - t0, 1)
    data = _extract_json(raw)
    return data, raw, seconds


def normalize_verdict(value):
    v = str(value or '').strip().lower()
    aliases = {
        'match': 'match', 'مطابقت': 'match', 'تطابق': 'match',
        'partial': 'partial', 'نسبی': 'partial', 'تا حدی': 'partial',
        'mismatch': 'mismatch', 'عدم تطابق': 'mismatch', 'مغایرت': 'mismatch',
    }
    return aliases.get(v, 'unknown')


def render_report(data, raw=''):  # noqa: ARG001
    """گزارش فارسی خوانا از JSON تحلیل (برای فیلد analysis و حالت بدون تمپلیت)."""
    verdict_fa = {'match': 'تطابق دارد', 'partial': 'تطابق نسبی',
                  'mismatch': 'عدم تطابق'}.get(data.get('verdict'), 'نامشخص')
    lines = [f'حکم تطابق: {verdict_fa}',
             f'امتیاز: {data.get("score", "—")} از ۱۰۰', '']
    if data.get('summary'):
        lines += ['خلاصه:', data['summary'], '']
    for key, title in (('aligned_points', 'موارد منطبق با کارتابل/وظیفه'),
                       ('discrepancies', 'موارد مغایر یا ناقص'),
                       ('unfulfilled_instructions', 'دستورالعمل‌های انجام‌نشده'),
                       ('seller_claims', 'قول‌ها و ادعاهای فروشنده')):
        items = data.get(key) or []
        if items:
            lines.append(f'{title}:')
            lines += [f'- {it}' for it in items]
            lines.append('')
    if data.get('recommendation'):
        lines += ['توصیه:', data['recommendation']]
    return '\n'.join(lines).strip()


# ------------------------------------------------------------------ پردازش یک کار

def process_job(conn, job):
    job_id = job['id']
    write_status(current_job=job_id, current_job_title=job.get('title') or '')
    log(f'شروع پردازش مکالمهٔ #{job_id}: {job.get("title") or job.get("audio")}')
    info = {}
    try:
        context = job.get('context_snapshot') or {}
        if isinstance(context, str):
            context = json.loads(context or '{}')
        audio_rel = job['audio']
        audio_path = MEDIA_ROOT / audio_rel
        if not audio_path.exists():
            raise FileNotFoundError(f'فایل صوتی پیدا نشد: {audio_path}')

        # ۱) گفتار به متن
        t0 = time.time()
        segments, stt_info = get_transcriber().transcribe(audio_path)
        info['stt'] = f'faster-whisper large-v3 ({stt_info["device"]})'
        info['language'] = stt_info['language']
        info['audio_seconds'] = stt_info['duration']
        info['stt_seconds'] = round(time.time() - t0, 1)
        log(f'STT تمام شد: {len(segments)} قطعه، زبان={stt_info["language"]}, '
            f'{info["stt_seconds"]} ثانیه.')
        if not segments:
            raise RuntimeError('هیچ گفتاری در فایل پیدا نشد (خالی یا بدون صدا).')
        write_status(current_job=job_id, stage='diarizing')

        # ۲) تفکیک گویندگان
        t0 = time.time()
        segments, diar_info = get_diarizer().label(segments, audio_path)
        info['diarization'] = diar_info.get('backend', 'none')
        info['speakers'] = diar_info.get('speakers', 0)
        info['diarize_seconds'] = round(time.time() - t0, 1)
        talk_stats = diar_info.get('talk_seconds')

        member_name = (context.get('member') or {}).get('name') or ''
        transcript_text = format_transcript(segments, talk_stats, member_name)
        meta = f'مدت مکالمه: {_ts(stt_info["duration"])} ساعت؛ زبان: {stt_info["language"]}'
        write_status(current_job=job_id, stage='analyzing')

        # ۳) تحلیل تطابق با Qwen4 لوکال
        t0 = time.time()
        from llm_server import start_server as ensure_server
        ok, msg = ensure_server()
        if not ok:
            raise RuntimeError(f'سرور مدل لوکال بالا نیامد: {msg}')
        info['llm'] = f'{LLM_MODEL} @ {LLM_URL}'
        data, raw, llm_seconds = analyze_with_llm(context, transcript_text, meta)
        info['llm_seconds'] = llm_seconds
        verdict = normalize_verdict(data.get('verdict'))
        data['verdict'] = verdict
        try:
            data['score'] = max(0, min(100, int(data.get('score') or 0)))
        except (TypeError, ValueError):
            data['score'] = 0
        report = render_report(data)

        finish_job(conn, job, status='done', transcript=transcript_text,
                   segments=segments, analysis=report, analysis_data=data,
                   verdict=verdict, pipeline_info=info, error_message='')
        log(f'مکالمهٔ #{job_id} تحلیل شد: verdict={verdict}, score={data["score"]}.')
    except Exception as exc:  # noqa: BLE001
        err = f'{type(exc).__name__}: {exc}'
        log(f'خطای مکالمهٔ #{job_id}: {err}')
        traceback.print_exc()
        info['failed_at'] = datetime.now().isoformat(timespec='seconds')
        finish_job(conn, job, status='error', error_message=err[:2000],
                   pipeline_info=info)


# ------------------------------------------------------------------ حلقهٔ اصلی

def main():
    parser = argparse.ArgumentParser(description='AI Worker تحلیل مکالمات (لوکال)')
    parser.add_argument('--once', action='store_true', help='فقط یک کار پردازش کن')
    parser.add_argument('--interval', type=int, default=5, help='فاصلهٔ بررسی صف (ثانیه)')
    args = parser.parse_args()

    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
        except Exception:  # noqa: BLE001
            pass
    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    log(f'AI Worker شروع به کار (pid={os.getpid()}). صف هر {args.interval} ثانیه بررسی می‌شود.')
    conn = None
    processed = 0
    while not STOP:
        try:
            if conn is None or conn.closed:
                conn = connect_db()
            job = claim_job(conn)
        except Exception as exc:  # noqa: BLE001
            log(f'خطای دیتابیس: {exc} — تلاش دوباره تا ۳۰ ثانیه دیگر.')
            conn = None
            if args.once:
                return 1
            time.sleep(30)
            continue
        if job:
            process_job(conn, job)
            processed += 1
            write_status(processed=processed, current_job=None)
            if args.once:
                break
        else:
            write_status(processed=processed, current_job=None)
            if args.once:
                log('صف خالی است — کاری برای پردازش نبود.')
                break
            time.sleep(args.interval)
    try:
        STATUS_FILE.unlink(missing_ok=True)
    except OSError:
        pass
    log('Worker متوقف شد.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
