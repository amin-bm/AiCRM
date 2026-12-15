# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, r'D:\AICRM\AiCRM')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
import django; django.setup()
import numpy as np, torch
from callaudit.models import CallSession
from callaudit.worker import _load_audio_16k, ECAPA_DIR, _ensure_ecapa_files, Diarizer, MIN_CLUSTER_TALK
from sklearn.cluster import AgglomerativeClustering

segs = CallSession.objects.get(id=7).segments
wav = _load_audio_16k(r'D:\AICRM\AiCRM\media\calls\01_aWwDe8h.mp3')
_ensure_ecapa_files()
from speechbrain.inference.speaker import EncoderClassifier
ec = EncoderClassifier.from_hparams(source=str(ECAPA_DIR), savedir=str(ECAPA_DIR), run_opts={'device':'cpu'})

emb_list, idx_list = [], []
with torch.no_grad():
    for i, s in enumerate(segs):
        if s['end'] - s['start'] < 0.3:
            continue
        a = int(s['start']*16000); b = int(s['end']*16000)
        if b - a < 1600: continue
        e = ec.encode_batch(wav[:, a:b])
        e = torch.nn.functional.normalize(e, dim=-1)
        emb_list.append(e.squeeze(0).cpu().numpy()); idx_list.append(i)
X = np.vstack(emb_list)
m = AgglomerativeClustering(n_clusters=None, distance_threshold=0.5, metric='cosine', linkage='average')
before = dict(enumerate(m.fit_predict(X)))
print('MIN_CLUSTER_TALK =', MIN_CLUSTER_TALK)
print('clusters BEFORE merge:', len(set(before.values())))
after = Diarizer._merge_tiny_clusters(X, idx_list, segs, before)
print('clusters AFTER  merge:', len(set(after.values())))
# ground truth: seller {0,2,4,8}, buyer {1,3,7}; ambiguous short: 5,6,9,10
A = {0,2,4,8}; B = {1,3,7}
def spk(pos): return after[pos]
groups = {}
for pos, seg_i in enumerate(idx_list):
    groups.setdefault(spk(pos), []).append(seg_i)
for g, members in sorted(groups.items()):
    texts = [segs[i]['text'][:32] for i in members]
    print(f'  cluster {g}: segs {members} -> {texts}')
# accuracy on clear segments
okA = sum(1 for p,i in enumerate(idx_list) if i in A and spk(p)==spk(0))
okB = sum(1 for p,i in enumerate(idx_list) if i in B and spk(p)==spk(1))
print(f'CLEAR-SEG ACCURACY: seller {okA}/{len(A)}, buyer {okB}/{len(B)}')
