// Host-only independent importer. Report sounding attacks, ignoring tied continuations.
const fs = require('node:fs');
const {alphaTab} = require('../render_deps.cjs');
if (!alphaTab.importer.ScoreLoader) throw new Error('Missing alphaTab importer');
if (process.argv[2]) {
  const score = alphaTab.importer.ScoreLoader.loadScoreFromBytes(
    new Uint8Array(fs.readFileSync(process.argv[2])));
  const tracks = score.tracks.map(track => {
    let attacks = 0;
    for (const staff of track.staves) {
      if (staff.bars.length !== score.masterBars.length) throw new Error('Truncated staff');
      for (const bar of staff.bars) for (const voice of bar.voices)
        for (const beat of voice.beats) for (const note of beat.notes)
          if (!note.isTieDestination) attacks++;
    }
    return {name: track.name, attacks};
  });
  process.stdout.write(JSON.stringify({bars: score.masterBars.length, tracks}));
}
