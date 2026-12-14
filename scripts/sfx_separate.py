"""Split a WAV into speech / music / effects with BandIt (Divide and Remaster) and keep the effects.

Runs inside the separator venv made by scripts\\install_voice_separator.cmd -Effects, not the app's
Python. Model code: ZFTurbo/Music-Source-Separation-Training (MIT), BandIt+ by K. Watcharasupat
(model_bandit_plus_dnr_sdr_11.47). Only the model files are used; the training stack that the
package __init__ files import (Lightning, asteroid, torchmetrics) is stubbed out.

usage: python sfx_separate.py --msst DIR --checkpoint FILE --config FILE input.wav effects.wav
       python sfx_separate.py --msst DIR --checkpoint FILE --config FILE --check   (load the model only)
"""
import argparse
import sys
import types
from pathlib import Path

import numpy as np
import soundfile
import torch
import yaml


class ConfigLoader(yaml.SafeLoader):
    """SafeLoader plus !!python/tuple, which the MSST configs use (e.g. mixup_probs)."""


ConfigLoader.add_constructor('tag:yaml.org,2002:python/tuple',
                             lambda loader, node: tuple(loader.construct_sequence(node)))


def read_config(config_path):
    return yaml.load(Path(config_path).read_text(encoding='utf-8'), Loader=ConfigLoader)


def load_model(msst, config_path, checkpoint):
    sys.path.insert(0, str(msst))
    # models/bandit/core/__init__.py pulls in the whole training stack; register the package without it.
    for name, folder in (('models', 'models'), ('models.bandit', 'models/bandit'),
                         ('models.bandit.core', 'models/bandit/core')):
        if name not in sys.modules:
            package = types.ModuleType(name)
            package.__path__ = [str(Path(msst) / folder)]
            sys.modules[name] = package
    if 'pytorch_lightning' not in sys.modules:
        lightning = types.ModuleType('pytorch_lightning')
        lightning.LightningModule = torch.nn.Module
        sys.modules['pytorch_lightning'] = lightning
    from models.bandit.core.model import MultiMaskMultiSourceBandSplitRNNSimple

    config = read_config(config_path)
    model = MultiMaskMultiSourceBandSplitRNNSimple(**config['model'])
    state = torch.load(checkpoint, map_location='cpu', weights_only=True)  # tensors only, no pickled code
    if isinstance(state, dict) and 'state_dict' in state:
        state = state['state_dict']
    if isinstance(state, dict) and 'state' in state:
        state = state['state']
    model.load_state_dict(state)
    return model.eval(), config


def separate(model, audio, chunk, stems, device):
    """Overlap-add over chunks (half overlap, linear fades). audio: (channels, samples) float32."""
    channels, total = audio.shape
    step = chunk // 2
    fade = np.ones(chunk, dtype=np.float32)
    ramp = np.linspace(0, 1, step, dtype=np.float32)
    fade[:step], fade[-step:] = ramp, ramp[::-1]
    padded = np.pad(audio, ((0, 0), (step, step + chunk)))
    out = {name: np.zeros_like(padded) for name in stems}
    weight = np.zeros(padded.shape[1], dtype=np.float32)
    with torch.no_grad():
        for start in range(0, total + step, step):
            piece = torch.from_numpy(padded[:, start:start + chunk]).unsqueeze(0).to(device)
            result = model(piece)[0].float().cpu().numpy()  # (stems, channels, samples)
            for index, name in enumerate(stems):
                out[name][:, start:start + chunk] += result[index] * fade
            weight[start:start + chunk] += fade
    weight = np.maximum(weight, 1e-6)
    return {name: (value / weight)[:, step:step + total] for name, value in out.items()}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--msst', required=True)
    parser.add_argument('--checkpoint', required=True)
    parser.add_argument('--config', required=True)
    parser.add_argument('--keep', default='effects', help='comma list of stems to keep (speech, music, effects)')
    parser.add_argument('--check', action='store_true', help='load config and weights, then exit')
    parser.add_argument('input', nargs='?')
    parser.add_argument('output', nargs='?')
    args = parser.parse_args(argv)
    if not args.check and not (args.input and args.output):
        parser.error('input and output are required')
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model, config = load_model(args.msst, args.config, args.checkpoint)
    if args.check:
        print(f"ok device={device} stems={','.join(config['model']['stems'])}")
        return
    model.to(device)
    audio, rate = soundfile.read(args.input, dtype='float32', always_2d=True)
    if rate != config['audio']['sample_rate']:
        raise SystemExit(f"input must be {config['audio']['sample_rate']} Hz, got {rate}")
    stems = config['model']['stems']
    keep = [s.strip() for s in args.keep.split(',') if s.strip()]
    if not keep or any(s not in stems for s in keep):
        raise SystemExit(f'--keep must be from {stems}')
    parts = separate(model, audio.T.copy(), config['audio']['chunk_size'], stems, device)
    result = sum(parts[name] for name in keep)
    soundfile.write(args.output, result.T, rate, subtype='PCM_16')
    print(f'device={device} kept={",".join(keep)} seconds={audio.shape[0] / rate:.1f}')


if __name__ == '__main__':
    main()
