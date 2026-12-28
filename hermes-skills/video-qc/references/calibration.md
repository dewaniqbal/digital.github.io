# How the lip-sync score was set

SyncNet compares the mouth with the voice and gives a confidence and a time offset. Tested in December 2026.

| Clip | Confidence | Sound late |
|---|---|---|
| Real filmed speech 1 (LatentSync demo) | 6.4 | 0 ms |
| Real filmed speech 2 | 4.1 to 4.8 | 0 ms |
| Real filmed speech 3 | 6.3 | +40 to +80 ms |
| Kling Avatar v2 sample | 8.4 | +40 ms |
| Sync Lipsync v2 Pro sample | 9.4 | -40 ms |
| Sync Lipsync v2 sample | 7.3 | -40 ms |
| OmniHuman 1.5 sample | 6.0 | +80 ms |
| The 11 clips, first 8 s, each with one wrong voice | 0.3 to 2.4 | - |

- **Match rule:** confidence at least 3.0 **and** delay at most 320 ms. Tested by cutting the 11 clips into sections
  and pairing them with other clips' voices and with reversed speech:

  | Section length | Wrong pairings | Wrongly accepted | Correct pairings | Wrongly rejected |
  |---|---|---|---|---|
  | 3 s | 1,575 | 1.5% | 75 | 1.3% |
  | 5 s | 1,007 | 0 | 53 | 0 |
  | 8 s | 425 | 0 | 25 | 0 |

  The sections overlap and come from only 11 clips, and the limit was chosen on this same data, so expect some
  mistakes on new videos. A sound delay over 320 ms is reported as "no match".
- **Known failure:** in a later test, 5 seconds of *reversed* speech was accepted with confidence 3.4 at +40 ms. So 3.0
  to 4.0 is now reported as "unclear", scores below 80, and is never corrected automatically.
- **Known delays:** each clip was shifted by -200, -80, +80 and +200 ms; the change was found to within one frame (40 ms).
- **Delay score:** from ITU-R BT.1359. People notice sound more than 45 ms early or 125 ms late. The limits are
  90 ms early and 185 ms late.
- **A higher confidence is not always better.** AI clips score above real filmed speech, because models are trained to
  please this kind of check. Everything from 6 upwards therefore gets full marks.
- **Rejected idea:** comparing mouth opening with loudness. The match was only 0.14 to 0.23, too weak to use.

The commercial samples are the makers' own showcase clips with different faces and voices. They test the checker. They
are **not** a fair ranking of the models.
