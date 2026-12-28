# Getting better lip-sync

No model is perfect every time. The input decides most of the result.

## Photo
- Face the camera, eyes open, mouth closed and relaxed.
- Even light and a sharp face. Nothing over the mouth: no hand, microphone or mask.
- One person, head and shoulders visible, some space above the head.
- Same shape as the final video (vertical photo for 9:16).

## Source video for `sync` and `sync-pro`
- At least as long as the voice. The script stops if it is shorter.
- Face visible in every frame, with no fast turns and no cuts.

## Voice
- One speaker, no music, no echo. Add music only in the finish step.
- Normal speed. Very fast speech blurs mouth shapes.

## Problems and fixes

| Problem | Try |
|---|---|
| Mouth is early or late all the way through | Run `finish` again on the raw video; do not move the audio by hand in another editor |
| Mouth barely moves | Clearer, louder voice; closer photo |
| Teeth or lips warp | Sharper photo with a closed mouth; `kling-pro` instead of `kling-standard` |
| Too much head movement | Prompt: "calm presenter, looks at camera, small natural head movement" |
| Good movement, weak mouth | Run the raw video through `sync-pro` with the same voice (a second charge) |
| Sync gets worse over time | Split the script into parts of 15 to 30 seconds |
| Caption letters appear as boxes | Install a font for that language and pass it with `--font` |
