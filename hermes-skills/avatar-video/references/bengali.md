# Bengali videos

- Use the `eleven_v3` voice model (the default) with `"language": "bn"`. ElevenLabs lists Bengali for v3;
  `eleven_multilingual_v2` does not appear to support it.
- The accent comes from the voice, not the language setting. Pick a voice described as Bangladeshi or Dhaka.
  Found in the ElevenLabs library in December 2026 (descriptions are the makers' own; listen before choosing):

  | Voice | ID | Described as |
  |---|---|---|
  | Tanvir | `SamfdZr6Xh6ZtPUGZUhg` | Dhaka, confident, for ads |
  | Rafiq | `vC6pj42liviC5Pho8d1X` | Dhaka standard, calm |
  | Shoaib Hosain | `AYZVpXenL6tW7wJQzXb6` | Bangladeshi, ads and business |
  | Ahasan | `vk91MhJE73Z3oZlv7LCD` | Bangladeshi, stories and explainers |
  | Mitali | `rMNgmORtjbLUZa1O5ra4` | Bangladeshi, female, stories and ads |

  Avoid voices described as West Bengal or Kolkata if the audience is in Bangladesh.
- Write numbers, brand names and English words the way they are spoken in Bangla letters if the voice misreads them.
- Captions need a Bengali font: `sudo apt install fonts-noto-core`, then `"font": "Noto Sans Bengali"`.
- Ask a Bangladeshi speaker to listen before paying for video. No script can judge pronunciation.
