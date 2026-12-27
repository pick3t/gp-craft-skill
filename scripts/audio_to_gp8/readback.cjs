// Host-only importer for single-staff drafts. Retain rests and both tie directions.
const fs = require('node:fs');
const {alphaTab} = require('../render_deps.cjs');
if (!alphaTab.importer.ScoreLoader) throw new Error('Missing alphaTab importer');

if (process.argv[2]) {
  const warnings = [];
  console.warn = (...args) => warnings.push(args.join(' '));
  const score = alphaTab.importer.ScoreLoader.loadScoreFromBytes(
    new Uint8Array(fs.readFileSync(process.argv[2])));
  const expected = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
  if (score.tracks.length !== expected.length) throw new Error('Track count mismatch');
  let notes = 0, beats = 0;
  const tracks = score.tracks.map((track, i) => {
    const bars = track.staves.flatMap(staff => staff.bars);
    if (bars.length !== score.masterBars.length || bars.length !== expected[i].length)
      throw new Error('Truncated staff');
    let attacks = 0;
    bars.forEach((bar, j) => {
      const actual = bar.voices.flatMap(voice => voice.beats.map(beat => {
        beats++;
        return [beat.displayDuration, beat.notes.map(note => {
          notes++;
          if (!note.isTieDestination) attacks++;
          if (!Number.isFinite(note.realValue) || note.realValue === 0)
            throw new Error('Invalid sounding MIDI value');
          return [note.realValue, note.string || null, Number.isFinite(note.fret) ? note.fret : null,
            !!note.isTieDestination, !!note.isTieOrigin];
        }).sort()];
      }));
      const wanted = expected[i][j].map(([ticks, group]) => [ticks, group.sort()]);
      if (JSON.stringify(actual) !== JSON.stringify(wanted))
        throw new Error(`GPIF mismatch on ${track.name}, bar ${j+1}`);
    });
    return {name: track.name, attacks};
  });
  if (warnings.length) throw new Error('Importer warnings: ' + warnings.join('\n'));
  process.stdout.write(JSON.stringify({bars: score.masterBars.length, tracks, notes, beats,
    warnings, midi_zero: 0, differences: 0}));
}
