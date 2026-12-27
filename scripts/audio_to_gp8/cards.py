"""Generate local blind comparisons. The separate mapping is for the custodian only."""

import array
import base64
import io
import math
import secrets
import sys
import wave
from pathlib import Path

from .common import RATE, digest, read_json, write_json
from .media import ffmpeg


def clip(path, start, end, channel):
    audio_filter = ["-af", f"pan=mono|c0=c{channel}"] if channel is not None else []
    raw = ffmpeg(
        "-protocol_whitelist",
        "file",
        "-ss",
        str(start),
        "-i",
        str(Path(path).resolve()),
        "-t",
        str(end - start),
        "-map",
        "0:a:0",
        *audio_filter,
        "-ac",
        "1",
        "-ar",
        str(RATE),
        "-f",
        "s16le",
        "pipe:1",
    )
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if abs(len(samples) - round((end - start) * RATE)) > 2:
        raise ValueError("review audio does not cover the selected interval")
    if not any(samples):
        raise ValueError("silent review clip, choose a different region")
    return samples


def data_url(samples, gain):
    buf = io.BytesIO()
    pcm = array.array("h", (round(v * gain) for v in samples))
    if sys.byteorder != "little":
        pcm.byteswap()
    with wave.open(buf, "wb") as stream:
        stream.setparams((1, 2, RATE, 0, "NONE", ""))
        stream.writeframes(pcm.tobytes())
    return "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def cards(job, alternate, destination, *, right=False, limit=10):
    """Reference and first version come from the validated stereo audition."""
    regions = read_json(job / "out/uncertain_regions.json")["regions"]
    if limit < 1 or not regions:
        raise ValueError("select at least one review region")
    first = job / "out/audition.flac"
    rows = []
    key = {}
    for index, item in enumerate(regions[:limit], 1):
        a, b = map(float, (item["start_s"], item["end_s"]))
        if not 0 <= a < b <= a + 60:
            raise ValueError("invalid review interval")
        candidates = [clip(first, a, b, 1), clip(alternate, a, b, 1 if right else None)]
        swap = secrets.randbelow(2)
        key[index] = "B" if swap else "A"
        samples = [clip(first, a, b, 0), *candidates[:: (-1 if swap else 1)]]
        rms = [math.sqrt(sum(x * x for x in s) / len(s)) for s in samples]
        target = min(4000, min(r * 30000 / max(map(abs, s)) for r, s in zip(rms, samples)))
        rows.append(f"<section><h2>#{index} · {a:.2f}–{b:.2f} s</h2>")
        for label, s, r in zip(("原音", "A", "B"), samples, rms):
            rows.append(
                f'<label>{label}<audio controls src="{data_url(s, target / r)}"></audio></label>'
            )
        rows.append(
            '<select required><option value="">选择</option><option>A</option><option>B</option>'
            "<option>相同</option><option>无法判断</option></select></section>"
        )
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    html = destination / "review.html"
    token = secrets.token_hex(12)
    html.write_text(
        """<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>A/B</title><style>body{font:18px system-ui;margin:2rem auto;max-width:42rem}
label{display:flex;align-items:center;justify-content:space-between;margin:.4rem}
audio{width:84%}section{border-top:1px solid #888;margin:1em 0;padding:.5rem}
select,button{font:inherit;padding:.35em}</style><h1>盲听对照</h1>
播放速度 <select id="speed"><option>1</option><option>0.75</option><option>0.5</option></select>
<form>"""
        + "".join(rows)
        + '''<button>锁定选择并导出</button></form><script>
const players=document.querySelectorAll('audio'), form=document.querySelector('form');
document.querySelector('#speed').onchange=e=>players.forEach(p=>{p.preservesPitch=true;p.playbackRate=+e.target.value});
players.forEach(p=>p.onplay=()=>players.forEach(q=>{if(q!==p)q.pause()}));
form.onsubmit=e=>{
 e.preventDefault();
 const votes=Array.from(form.querySelectorAll('select'),s=>{s.disabled=true;return s.value});
 const url=URL.createObjectURL(new Blob([JSON.stringify({id:"'''
        + token
        + """",votes})],{type:'application/json'}));
 const link=document.createElement('a');link.href=url;link.download='votes.json';link.click();
 setTimeout(()=>URL.revokeObjectURL(url),1000);
};
</script></html>""",
        encoding="utf-8",
    )
    write_json(destination / "private.json", dict(id=token, draft=key, review_sha256=digest(html)))
    (destination / "private.json").chmod(0o600)
