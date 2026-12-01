# Name pronunciation (voice)

Text-to-speech can mispronounce unusual names. JARVIS can respell chosen words just before they are spoken. The display text never changes.

The words are personal, so they are **not** in the repository. Provide them as configuration on the voice worker:

- `VOICE_PRONUNCIATION` = `off` (default) | `joined` | `syllables`: which respelling set to use.
- `VOICE_PRONUNCIATIONS_JSON` (a JSON object) **or** `VOICE_PRONUNCIATIONS_FILE` (path to a JSON file):

```json
{
  "joined":    { "Marisol": "Mahreesol", "Vance": "Vahnss" },
  "syllables": { "Marisol": "Mah-ree-sol", "Vance": "Vahnss" }
}
```

Only whole words are replaced, possessives keep their `'s`, and a name split across streamed chunks is still handled.
With the filter off, or on but with no configuration, nothing is changed. Listen to the result and keep whichever set sounds better.
