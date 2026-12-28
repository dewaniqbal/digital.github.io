"""SyncNet inference: does the mouth match the voice?

Network layout follows Chung & Zisserman, "Out of time: automated lip sync in the wild" (2016) and the
public syncnet_python code (MIT). Weights are downloaded by video_qc.py setup.
"""
import pickle
import types

import numpy as np
import torch
from torch import nn

SEARCH = 15  # frames searched each way, at 25 fps


def _block(conv, norm, *pool):
    return [conv, norm(conv.out_channels), nn.ReLU(inplace=True), *pool]


class SyncNet(nn.Module):
    def __init__(self):
        super().__init__()
        c2, c3, n2, n3 = nn.Conv2d, nn.Conv3d, nn.BatchNorm2d, nn.BatchNorm3d
        self.netcnnaud = nn.Sequential(
            *_block(c2(1, 64, 3, padding=1), n2, nn.MaxPool2d(1, 1)),
            *_block(c2(64, 192, 3, padding=1), n2, nn.MaxPool2d(3, (1, 2))),
            *_block(c2(192, 384, 3, padding=1), n2),
            *_block(c2(384, 256, 3, padding=1), n2),
            *_block(c2(256, 256, 3, padding=1), n2, nn.MaxPool2d(3, 2)),
            *_block(c2(256, 512, (5, 4)), n2))
        self.netcnnlip = nn.Sequential(
            *_block(c3(3, 96, (5, 7, 7), stride=(1, 2, 2)), n3, nn.MaxPool3d((1, 3, 3), (1, 2, 2))),
            *_block(c3(96, 256, (1, 5, 5), stride=(1, 2, 2), padding=(0, 1, 1)), n3,
                    nn.MaxPool3d((1, 3, 3), (1, 2, 2), padding=(0, 1, 1))),
            *_block(c3(256, 256, (1, 3, 3), padding=(0, 1, 1)), n3),
            *_block(c3(256, 256, (1, 3, 3), padding=(0, 1, 1)), n3),
            *_block(c3(256, 256, (1, 3, 3), padding=(0, 1, 1)), n3, nn.MaxPool3d((1, 3, 3), (1, 2, 2))),
            *_block(c3(256, 512, (1, 6, 6)), n3))
        head = lambda: nn.Sequential(nn.Linear(512, 512), nn.BatchNorm1d(512), nn.ReLU(), nn.Linear(512, 1024))
        self.netfcaud, self.netfclip = head(), head()

    def audio(self, x):
        return self.netfcaud(self.netcnnaud(x).flatten(1))

    def lips(self, x):
        return self.netfclip(self.netcnnlip(x).flatten(1))


class _TensorsOnly(pickle.Unpickler):
    """The published file predates PyTorch's safe format, so refuse everything except plain tensors."""
    ALLOWED = {("collections", "OrderedDict"), ("torch._utils", "_rebuild_tensor"),
               ("torch._utils", "_rebuild_tensor_v2"), ("torch._utils", "_rebuild_parameter"),
               ("torch", "FloatStorage"), ("torch", "LongStorage"),
               ("torch.cuda", "FloatStorage"), ("torch.cuda", "LongStorage")}

    def find_class(self, module, name):
        if (module, name) not in self.ALLOWED:
            raise pickle.UnpicklingError(f"refused {module}.{name} in the model file")
        return super().find_class(module, name)


_SAFE_PICKLE = types.SimpleNamespace(
    __name__="safe_pickle", Unpickler=_TensorsOnly, load=lambda f, **k: _TensorsOnly(f, **k).load())


def load(path):
    net = SyncNet()
    net.load_state_dict(torch.load(path, map_location="cpu", weights_only=False, pickle_module=_SAFE_PICKLE))
    return net.eval()


@torch.inference_mode()
def lip_features(net, faces, batch=16):
    """faces: uint8 array (frames, 224, 224, 3) in BGR at 25 fps."""
    x = torch.from_numpy(faces).permute(3, 0, 1, 2).float()
    n = x.shape[1] - 5
    return torch.cat([net.lips(torch.stack([x[:, i:i + 5] for i in range(s, min(n, s + batch))]))
                      for s in range(0, n, batch)])


@torch.inference_mode()
def audio_features(net, pcm, n, batch=64):
    """pcm: int16 mono at 16 kHz."""
    from python_speech_features import mfcc
    x = torch.from_numpy(mfcc(pcm, 16000).T.astype("float32"))[None]
    n = min(n, (x.shape[2] - 20) // 4)
    return torch.cat([net.audio(torch.stack([x[:, :, i * 4:i * 4 + 20] for i in range(s, min(n, s + batch))]))
                      for s in range(0, n, batch)])


def compare(lips, audio):
    """Return (mouth lag in frames, confidence, distance). Positive lag: the mouth is late."""
    n = min(len(lips), len(audio))
    lips, audio = lips[:n], audio[:n]
    padded = nn.functional.pad(audio, (0, 0, SEARCH, SEARCH))
    d = torch.stack([(lips - padded[k:k + n]).norm(dim=1) for k in range(2 * SEARCH + 1)]).mean(1).numpy()
    i = int(np.argmin(d))
    return SEARCH - i, float(np.median(d) - d[i]), float(d[i])
