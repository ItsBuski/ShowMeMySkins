<p align="center">
  <img src="docs/icon.png" width="96" alt="ShowMeMySkins icon">
</p>

<h1 align="center">ShowMeMySkins</h1>

<p align="center">
  See which skins and chromas you own for a champion <b>before you lock in</b>.<br>
  Free · Windows · Created by <b>ItsBuski</b>
</p>

<p align="center">
  <a href="https://github.com/ItsBuski/ShowMeMySkins/releases/latest"><b>⬇ Download the latest version</b></a>
</p>

<p align="center">
  <a href="https://www.youtube.com/@itsbuski"><img src="https://img.shields.io/badge/YouTube-@itsbuski-FF0000?style=for-the-badge&logo=youtube&logoColor=white" alt="YouTube @itsbuski"></a>
  &nbsp;
  <a href="https://www.tiktok.com/@itsbuski"><img src="https://img.shields.io/badge/TikTok-@itsbuski-000000?style=for-the-badge&logo=tiktok&logoColor=white" alt="TikTok @itsbuski"></a>
</p>

---

<p align="center">
  <img src="docs/overlay.png" height="420" alt="Overlay showing owned skins">
  &nbsp;
  <img src="docs/preview.png" height="420" alt="Skin preview with splash art and in-game chroma models">
</p>

## What it does

- During champion select, **click a champion** (without locking it) and a small overlay lists
  the skins you own for it, with how many chromas you have of each.
- **Hover a skin** to see its splash art and the in-game model of each chroma.
  Chromas you don't own are marked with a lock.
- Tick *"Also show the ones I don't own"* to also show the skins you don't own, in grey.
- The overlay opens by itself in champion select and **closes when you lock in** or leave.
- You can drag it anywhere. It remembers its position.
- **Speaks your client's language.** It switches to the language set in your League client:
  English, Spanish, French, German, Italian, Portuguese, Polish, Romanian, Greek, Hungarian,
  Czech, Russian, Turkish, Japanese, Korean, Chinese (Simplified and Traditional), Vietnamese,
  Thai and Indonesian. Other languages fall back to English.

## How to use it

1. Download `ShowMeMySkins-x.y.z-win64.zip` from
   [Releases](https://github.com/ItsBuski/ShowMeMySkins/releases/latest) and unzip it anywhere.
2. Run `ShowMeMySkins.exe`, before or after opening the game client.
3. Go into champion select and click a champion.

The app lives in the system tray, next to the clock, with *Show*, *About*, *Start with Windows*,
*Check for updates* and *Exit* options. Windows 11 may hide new tray icons behind the `^` arrow;
you can drag the icon onto the taskbar.

**Automatic updates:** when it starts, ShowMeMySkins checks this repository for a newer release
and asks you: *Update now*, *Later* or *Skip this version*. If you accept, it downloads the
release zip, verifies its SHA-256 checksum against the one GitHub publishes, replaces its own
files and restarts by itself. While running it checks again every 6 hours, but then only shows
a notification, so it never pops up in the middle of a game.

**Start with Windows (recommended):** on first launch you can tick *Start ShowMeMySkins with
Windows*. It then waits quietly in the tray, using almost no resources, and pops up by itself
in champion select, so you never have to open it manually. You can turn it off any time from
the tray menu. It is a per-user setting and needs no admin rights. If you move the folder,
open the app once so it updates the path.

> Windows SmartScreen may warn you the first time because the app is new and not code-signed.
> Click *More info → Run anyway*. The full source code is in this repository.

## Privacy and safety

- **Everything runs on your PC.** ShowMeMySkins only reads data from the game client running
  on your computer, through the client's local API (`127.0.0.1`).
- It **does not collect, store, or send any personal data**. The only internet connection it
  makes is to GitHub's public API (`api.github.com/repos/ItsBuski/ShowMeMySkins/releases/latest`)
  to check for updates, plus downloading the release zip if you accept an update. The only file
  it writes is its settings, in `%APPDATA%\ShowMeMySkins\config.json`.
- It **does not modify or inject into** the client or the game, and does not read game memory.
  It is a separate window.
- It only shows your own cosmetics, which you can already see in the client. It gives no
  competitive information.

<details>
<summary>League Client API endpoints used (read-only)</summary>

| Endpoint | Purpose |
|---|---|
| `GET /lol-summoner/v1/current-summoner` | Local player's id, to read their inventory |
| `GET /lol-champ-select/v1/session` + WebSocket event | Selected champion and lock-in detection |
| `GET /lol-gameflow/v1/gameflow-phase` + WebSocket event | Hide the overlay when leaving champion select |
| `GET /lol-champions/v1/inventories/{summonerId}/champions/{championId}` | Skins and chromas with ownership |
| `GET /lol-game-data/assets/...` | Skin and chroma images served by the client |
| `GET /riotclient/region-locale` | Client language, to show the app in the same language |

</details>

## Build from source

Requires Windows and Python 3.12.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe overlay.py          # run
.venv\Scripts\python.exe overlay.py --demo   # run with fake data, no client needed
```

To build the distributable `.exe` and zip:

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller
.\build.bat
```

The output is `dist\ShowMeMySkins-1.3.0-win64.zip`. When releasing a new version, update
`APP_VERSION` in `overlay.py` and the numbers in `version_info.txt`; `build.bat` reads the version from `overlay.py`.

## Follow ItsBuski

Videos about games, music, game development and opinions:

- **YouTube:** [youtube.com/@itsbuski](https://www.youtube.com/@itsbuski)
- **TikTok:** [tiktok.com/@itsbuski](https://www.tiktok.com/@itsbuski)

## License

Freeware, free to use. See [LICENSE](LICENSE).

## Legal

ShowMeMySkins isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot
Games or anyone officially involved in producing or managing Riot Games properties. Riot Games,
and all associated properties are trademarks or registered trademarks of Riot Games, Inc.
