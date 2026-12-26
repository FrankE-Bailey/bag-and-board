# Bag & Board

![Bag & Board](static/logo.png)

Formerly the Mylar AirDC++ Finder; it no longer needs Mylar.

A local web app for a comic collection. It keeps its own catalogue of your series (topped up from ComicVine), finds
missing issues on the DC++ hubs (through AirDC++), Easynews and usenet, downloads the ones you pick and files them
into your library. Downloaded archives are never altered: files are only moved, renamed or unpacked from multi-part
RARs, and their metadata lives in the app's own database.

## Setup (one-off)

1. **AirDC++:** turn on the Web Server and have a web user for this tool, with search, download and queue permissions. Admin also works.
2. **Config:** copy `config.ini.example` to `config.ini` and fill in the `[airdcpp]` section:
   - `url`: the Web Server's address, for example `http://192.168.1.9:5600`
   - `user` and `password`: the web user's login

   `config.ini` is git-ignored.
3. **ComicVine:** put your API key in `[comicvine]` (or paste it in Settings). Add series from the Add series page.
4. **Library:** list the folders that hold your comics in `[library] roots`.
5. **Coming from Mylar?** In Settings → Library, point **Import from Mylar** at Mylar's data folder (the one holding
   `mylar.db` and `config.ini`) and press the button. Your series and their statuses come over, with Mylar's library
   folder, ComicVine key, SABnzbd and Newznab indexers wherever the app has none yet. Nothing already in the app is
   changed, Mylar's files are only read, and the import can be undone in Filing history.

## Run

Double-click `start.bat`, then open <http://localhost:8095>. The page is only reachable from this PC, unless
`[app] listen = network` is in `config.ini`: then other devices on your network can open `http://<this PC>:8095`
(allow port 8095 in Windows Firewall for private networks). There's no login, so only do that on a network you trust.

To start it with Windows:
1. Press Win+R and run `shell:startup`.
2. Put a shortcut to `start.bat` in the folder that opens.

## Using it

1. **Choose a mode.** **Wanted only** shows issues marked Wanted. **All missing** shows every issue you don't have, except future ones and those marked Archived or Ignored.
2. **Click a series** to search for each of its missing issues.
   - Searches are spaced at least 10 s apart so the hubs don't ban you.
   - A series with more than 40 missing issues asks how many to search first.
3. **Download what you want.** Tick the results you want and press **Download ticked**.
   - Each file goes to `<staging_dir>\<IssueID>\` first.
   - When a file finishes, the app files it into the series folder under the naming template (Settings).
   - The Queue panel shows progress and when the file has been filed; Filing history can undo it.
4. **Or let it pick.** Tick **Auto-download best** before clicking a series. When the search finishes, each issue's best pick (marked ★) is queued for you.
   - The pick score is the sum of points from the `[scoring]` section of `config.ini`: `digital`, `empire` and `largest` (the biggest matching file). Each defaults to 10.
   - Ties go to the higher match score. Trades/TPBs are never auto-picked. The Activity pane lists what was queued and anything that was refused.

If the app is closed while downloads finish, it files them the next time it starts.

## Backups

The app database (`data/app.db`: the catalogue, filing history, settings) is copied every day after 03:00 into
`data/backups` (Settings → Library → Backups to change the folder or back up now). The newest 7 days and one copy
for each of the 4 weeks before this one are kept.

To restore one: stop the app, copy the backup you want over `data/app.db` (keep the old one aside first), and
start the app again.

Backups hold everything in `app.db`, including the ComicVine key and the source logins saved in Settings: keep the
backup folder private.

## Tests

```
D:\Programs\Python310\python.exe -m unittest discover -s tests -v
```

To capture real AirDC++ API responses into `tests/fixtures/airdcpp/live/` (tokens redacted), run:

```
D:\Programs\Python310\python.exe tools\probe_airdcpp.py
```
