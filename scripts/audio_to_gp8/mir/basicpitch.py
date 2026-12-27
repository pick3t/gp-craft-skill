"""Export continuous activations, timing, bends and adaptive short events over ONNX."""

import os
import random
import sys
from importlib.metadata import version
from pathlib import Path

import basic_pitch
import numpy as np
import onnxruntime as ort
from basic_pitch.inference import Model, predict
from basic_pitch.note_creation import model_frames_to_time

from ..common import SEEDS, SOURCES, check_model, write_json
from .subdivisions import islands


class Network(Model):
    def __init__(self, requested):
        path = check_model(
            Path(basic_pitch.__file__).parent / "saved_models/icassp_2022/nmp.onnx",
            "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec",
        )
        self.model_type = self.MODEL_TYPES.ONNX
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        providers = ["CPUExecutionProvider"]
        gpu = "CUDAExecutionProvider"
        if requested != "cpu" and gpu in ort.get_available_providers():
            providers.insert(0, gpu)
        self.model = ort.InferenceSession(str(path), options, providers=providers)
        self.model.disable_fallback()
        self.provider = self.model.get_providers()[0]
        if requested == "cuda" and self.provider != gpu:
            raise RuntimeError("audio-basicpitch: CUDA provider unavailable, try --device cpu")


def export(model, name, minimum):
    wav = "../input/input.wav" if name == "mix" else f"stems/{name}.wav"
    raw, _, events = predict(wav, model, minimum_note_length=minimum, multiple_pitch_bends=True)
    if set(raw) != {"note", "onset", "contour"} or not all(
        x.size and np.isfinite(x).all() for x in raw.values()
    ):
        raise ValueError("invalid Basic Pitch activations")
    target = Path("bp_" + name)
    target.mkdir()
    np.savez_compressed(target / "activations.npz", **raw)
    np.save(target / "time.npy", model_frames_to_time(len(raw["note"])))
    notes = [
        dict(
            onset_sec=float(a),
            offset_sec=float(b),
            sounding_pitch=int(midi),
            confidence=float(conf),
            pitch_bends=None if bends is None else [int(v) for v in bends],
        )
        for a, b, midi, conf, bends in events
    ]
    write_json(target / "notes.json", notes)
    return len(notes)


if __name__ == "__main__":
    random.seed(SEEDS["python"])
    np.random.seed(SEEDS["numpy"])
    ort.set_seed(SEEDS["onnxruntime"])
    net = Network(os.environ["GP_DEVICE"])
    if sys.argv[1:] == ["probe"]:
        write_json(
            "basicpitch.json",
            dict(
                provider=net.provider,
                onnxruntime=ort.__version__,
                basic_pitch=version("basic-pitch"),
            ),
        )
    else:
        with np.load("f0_guitar.npz") as detected:
            density = islands(detected["pitch"], detected["prob"])
        density["notes"] = {k: export(net, k, density["minimum_ms"]) for k in SOURCES}
        density["provider"] = net.provider
        write_json("density.json", density)
