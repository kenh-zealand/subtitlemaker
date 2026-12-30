# Undertekst

Laver undertekster (`.srt`) til én video eller en hel mappe med videoer.
Virker på Linux og Windows og kræver ikke grafikkort.

1. **Finder talen** i lyden og springer musik og pauser over (Silero VAD).
2. **Lytter to gange** med to forskellige Whisper-modeller, lokalt på din maskine.
3. **Retter fejl** i navne, ordspil og misforståede ord: Claude eller ChatGPT sammenligner de to versioner.
4. **Oversætter** til dansk (eller et andet sprog) med en fast ordliste for hele filmen.
5. **Gemmer** korte undertekster ved siden af videoen: `Film.en.srt` og `Film.da.srt`.

**Lyden forlader aldrig din maskine.** Den genkendte tekst, filnavnet og mappens navn sendes
til den AI-tjeneste, du vælger. Vælg `--ai ingen`, hvis intet må sendes. Så får du kun råtekst på det
sprog, der tales.

## Det skal du have

- **Python 3.10 eller nyere**
- **ffmpeg**. Linux: `sudo apt install ffmpeg python3-venv`. Windows: `winget install Gyan.FFmpeg`
- **En AI-tjeneste** (kan sættes op inde i appen):
  - **Claude-abonnement** via [Claude Code](https://code.claude.com/docs), hvor du er logget ind.
  - **ChatGPT-abonnement** via [Codex](https://github.com/openai/codex), hvor du er logget ind (`codex login`).
  - **API-nøgle** fra Anthropic eller OpenAI. Afregnes pr. brug. Appen gemmer den i GNOME's nøglering;
    på kommandolinjen læses `ANTHROPIC_API_KEY` eller `OPENAI_API_KEY`.
- Ca. 2,5 GB ledig plads under første kørsel. Modellerne fylder ca. 1,4 GB bagefter.

## Som app på Linux

Kør `./installer-ikon.sh` én gang. Derefter ligger **Undertekst** i programmenuen.

Første gang åbner appen **Opsætning og konti**. Her vælger du Claude eller ChatGPT, logger ind eller
indsætter en API-nøgle, og installerer det, der mangler (ffmpeg, Python-miljø, talemodeller).
Fanen **Sådan virker det** forklarer processen.

I hovedvinduet:

- **Filer** / **Mappe**, eller træk videoer og mapper ind i vinduet.
- Vælg **sproget, der tales**, **sproget på underteksterne** og **kvalitet**.
- **Lav undertekster**: hver video får en fremgangslinje. **Pause** og **Stop** virker når som helst;
  det færdige gemmes, og næste kørsel fortsætter derfra.
- Når en video er færdig: **afspil** den med underteksten (VLC eller mpv), **ret** underteksten, eller
  åbn mappen.
- **Hold øje med mapper**: nye videoer i de valgte mapper får selv undertekster. Lukker du vinduet,
  arbejder appen videre i baggrunden og giver besked, når noget er færdigt.
- **Ordliste med navne** (i menuen): navne og fagord, der altid skal staves på en bestemt måde.

Indstillingerne gemmes i `~/.config/undertekst/`.

## Brug fra kommandolinjen

**Linux:** åbn en terminal i mappen, og skriv `./undertekst.sh`
**Windows:** dobbeltklik på `undertekst.bat`, eller træk en video eller mappe ind på den.

Første gang hentes to modeller (ca. 1,2 GB). Det sker kun én gang.

```
./undertekst.sh                                     spørger dig om det hele
./undertekst.sh "Film.mp4"                          én video
./undertekst.sh ~/Videoer/Serier                    hele mappen med undermapper
./undertekst.sh "smb://nas.local/video/Serier"      mappe på en NAS (skal være åben i filhåndteringen)
./undertekst.sh Film.mp4 -s en                      kun engelske undertekster til en engelsk film
```

På Windows skriver du `undertekst.bat` i stedet for `./undertekst.sh`.

| Flag | Betydning |
|---|---|
| `-s, --sprog` | Sprog på underteksterne (standard `da`) |
| `--tale` | Sproget, der tales, f.eks. `en`. Genkendes ellers automatisk |
| `-k, --kvalitet` | `grundig` (standard, to modeller) eller `hurtig` (kun den lille) |
| `-o, --output-dir` | Gem et andet sted end ved siden af videoen |
| `--ai` | `claude` (standard), `chatgpt`, `anthropic-api`, `openai-api` eller `ingen` (helt lokalt) |
| `--model` | Model hos AI-tjenesten, f.eks. `sonnet` eller `opus` til `claude` |
| `--ordliste` | Tekstfil med navne og fagord, der altid skal staves sådan |
| `--hent-modeller` | Hent talemodellerne og stop |
| `--ikke-undermapper` | Tag kun filer direkte i mappen |
| `--overskriv` | Erstat undertekster, der allerede findes |
| `--overvaag` | Bliv ved: tag nye videoer, og fortsæt selv efter en forbrugsgrænse |
| `--interval` | Minutter mellem kontroller (standard 10) |
| `--forfra` | Glem gemte mellemresultater |
| `-t, --threads` | Antal CPU-tråde |
| `-j, --ja` | Start uden at spørge |

## Godt at vide

- **Stop med Ctrl+C.** Kør samme kommando igen for at fortsætte. Færdige trin gemmes i `cache/`.
- **Videoer, der allerede har undertekster** på det valgte sprog, springes over. Filer, du selv har
  rettet i, overskrives ikke, medmindre du bruger `--overskriv`.
- **Tomme og defekte filer** springes over, og resten af mappen fortsætter.
- **Kan der ikke skrives i videoens mappe**, gemmes filerne i `Undertekster/` ved værktøjet.
- **Hentede modeller** kontrolleres med SHA-256.
- Resultatet er maskinlavet. Tjek navne, tal og citater, hvis teksten skal bruges til mere end at se filmen.
- Brug kun værktøjet til materiale, du har ret til at bearbejde.

Bygger på [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx),
[Whisper](https://github.com/openai/whisper) og [Silero VAD](https://github.com/snakers4/silero-vad).
