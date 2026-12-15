import sys, os
sys.path.insert(0, r'D:\AICRM\AiCRM')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
import django; django.setup()
import numpy as np, torch
from callaudit.models import CallSession
segs = CallSession.objects.get(id=7).segments
from callaudit.worker import _load_audio_16k, ECAPA_DIR, _ensure_ecapa_files
wav = _load_audio_16k(r'D:\AICRM\AiCRM\media\calls\01_aWwDe8h.mp3')
print('wav', tuple(wav.shape), wav.shape[1]/16000, 's')
_ensure_ecapa_files()
from speechbrain.inference.speaker import EncoderClassifier
ec = EncoderClassifier.from_hparams(source=str(ECAPA_DIR), savedir=str(ECAPA_DIR), run_opts={'device':'cpu'})
emb_list = []
for s in segs:
    a = int(s['start']*16000); b = int(s['end']*16000)
    with torch.no_grad():
        e = ec.encode_batch(wav[:, a:b])
    e = torch.nn.functional.normalize(e, dim=-1)
    emb_list.append(e.squeeze(0).cpu().numpy())
X = np.vstack(emb_list)
D = 1 - X @ X.T
np.set_printoptions(precision=2, suppress=True, linewidth=250)
print('pairwise dist:')
print(D)
A = [0,2,4,8]; B=[1,3,7]   # ground truth: seller segs / buyer segs
intra_A = [D[i,j] for i in A for j in A if i<j]
intra_B = [D[i,j] for i in B for j in B if i<j]
AB      = [D[i,j] for i in A for j in B]
print('mean intra A: %.3f  mean intra B: %.3f  mean A-B: %.3f' % (np.mean(intra_A), np.mean(intra_B), np.mean(AB)))
print('max intra-same: %.3f   min A-B: %.3f' % (max(max(intra_A), max(intra_B)), min(AB)))
# centroids
cA = X[A].mean(0); cA /= np.linalg.norm(cA)
cB = X[B].mean(0); cB /= np.linalg.norm(cB)
print('centroid dist A-B: %.3f' % (1 - cA @ cB))
for i in range(len(X)):
    print(i, 'dA=%.3f dB=%.3f' % (1 - X[i] @ cA, 1 - X[i] @ cB), segs[i]['text'][:40])
