# Hermes video skills

- `flow-video`: script to Google Flow prompts, then joins the clips with captions, music and even sound (free, no key, only Python and ffmpeg)
- `free-lipsync`: makes a video or photo speak any voice file (free, no key, runs on your own computer or VPS)
- `avatar-video`: script to finished avatar or product ad video (needs fal.ai and ElevenLabs keys)
- `video-qc`: measures lip-sync and fixes late sound (free, no key)

## Install

```bash
rm -rf /tmp/hermes-video && git clone --depth 1 --filter=blob:none --sparse -b claude/stoic-fermat-kq9gki https://github.com/dewaniqbal/digital.github.io /tmp/hermes-video
git -C /tmp/hermes-video sparse-checkout set hermes-skills
mkdir -p ~/.hermes/skills && cp -r /tmp/hermes-video/hermes-skills/flow-video /tmp/hermes-video/hermes-skills/free-lipsync /tmp/hermes-video/hermes-skills/avatar-video /tmp/hermes-video/hermes-skills/video-qc ~/.hermes/skills/
```

Then follow "Setup" in each `SKILL.md`. Put API keys in `~/.hermes/.env`, never in a repo or chat.
