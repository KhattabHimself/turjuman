# Tarjuman ترجمان

Live translation of the Friday khutbah and lessons, from Arabic into the languages of your community. The translation appears on the projector and on everyone's phone.

- **Projector screen**: large subtitles in one or two languages, with a QR code in the corner.
- **Phones**: attendees scan the QR code and pick their own language from all 35, plus text size and light or dark mode. The phone remembers the choice for next time. This works over mobile data, so no mosque Wi-Fi is needed and nothing has to be installed.
- **You only pay for languages people read**: the languages you tick are always translated. Any other language is translated only while at least one phone is reading it, and someone who picks it mid-khutbah also gets the last few sentences. To limit phones to the ticked languages instead, use Settings → Languages.
- **Listen on phones**: tap 🎧 Listen to hear the translation read aloud through earphones, in the chosen language. It costs money only while someone listens (roughly $0.50–1 per language for a 20-minute khutbah, however many people listen). Voice and service: Settings → Voice.
- **Speaker not talking in Arabic?** Set Settings → Languages → "The speaker talks in". Arabic then becomes one of the translations. (Quran and hadith recognition needs Arabic speech.)
- **Quran**: recited verses are recognised and shown with a *published* translation (📖 chip, e.g. *Al-Ikhlaas 112:1–4*). No AI wording is used for them.
- **Hadith**: quoted hadith are recognised and labelled with collection, number and grade (📜 chip, e.g. *Sahih al-Bukhari 1*, *Sunan Abi Dawud 1047*).
- **Recordings → subtitles**: drop in an audio or video file and get an `.srt` per language, plus a transcript with references.
- **History**: every session is saved and can be exported as `.txt` or `.srt`.

One [OpenRouter](https://openrouter.ai) key pays for everything: speech recognition, translation and voice.

## Start

Double-click **`start.bat`**. The control panel opens in your browser at `http://127.0.0.1:8765`.

1. **Settings** → paste your OpenRouter key (create one at openrouter.ai/settings/keys and give it a credit limit). It is stored in Windows Credential Manager.
2. **Settings** → tick your community's main languages (always translated, and listed first on phones), and the one or two for the projector.
3. **Live** → choose the microphone and press *Test level*. Speak, and the bar should move.
4. Click **🖥 Projector screen**, drag that window to the projector, then click it to go full screen.
5. Press **▶ Start**.

To test without a microphone, choose a "(PC sound)" device and play a khutbah video on the laptop.

## How it works

```
microphone ─► pause detection ─► speech-to-text (OpenRouter) ─► Quran/hadith recognition ─► translation per language ─► projector + phones
               (cuts at the                                        (offline, ~2 ms)            (in parallel)              (WebSocket)
                imam's pauses)
```

- Sentences are cut where the imam pauses, not every N seconds, so words aren't chopped or repeated. The Arabic appears first, and each translation follows about a second later.
- Silence costs nothing: audio is only sent when someone is speaking.
- The phone link is a free Cloudflare quick tunnel (`*.trycloudflare.com`). Only the read-only phone page is reachable through it; the control panel listens on `127.0.0.1` only.
- The Quran text and translations come from [fawazahmed0/quran-api](https://github.com/fawazahmed0/quran-api) (public domain). Hadith come from [fawazahmed0/hadith-api](https://github.com/fawazahmed0/hadith-api). Both are downloaded once into `data/` (~100 MB).

## Files

| Where | What |
|---|---|
| `%APPDATA%\Tarjuman\settings.json` | settings |
| `%APPDATA%\Tarjuman\sessions\` | session transcripts (`.jsonl`, and `.wav` if enabled) |
| `%APPDATA%\Tarjuman\logs\` | log file |
| `data\` | Quran and hadith data |

## Development

```
uv venv .venv --python 3.12 --python-preference only-managed
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\python.exe -m pytest tests
```
