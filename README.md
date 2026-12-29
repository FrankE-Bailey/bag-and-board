# Bag & Board

<img src="static/logo.png" alt="Bag &amp; Board" width="600">

**Your comic collection, finally having as much fun as you are.**

Remember the thrill of finding the one issue you were missing in a back-issue bin? Bag & Board brings that feeling
home. It knows every series you love, shows you what's on your shelf and what isn't, goes out and finds the gaps,
and files every new arrival neatly into place. You get the fun part: browsing covers, reading, and watching your
runs fill up.

---

## What you can do with it

### See your whole collection at a glance
- **Beautiful cover walls.** Every series is a gallery of covers, with a slider to make them as big as you like.
  Wraparound covers get the room they deserve.
- **A dashboard to start your day.** What's new this week in the series you follow, where you left off reading,
  and anything that needs a hand.
- **Click any cover for the full story.** A big cover view with everything about the issue right beside it:
  the title, the creators, the characters, the story arcs, the plot summary, and details about your copy.
- **Franchises and hero families.** Star Trek from five publishers in one place, and Star Wars apart from the X-Men.
  Series sort themselves, and you can change any of them. Each has its own page in Explore, where you can rename it,
  switch it off, add series, or read it all in order as a reading list, and the Library can group your covers by franchise.
- **Know what you have.** Digital or scan, file size, page quality, and duplicates spotted for you.

### Fill the gaps, the easy way
- **Wanted lists that work for you.** Mark what you're after and Bag & Board goes hunting. It searches GetComics
  from the start, with no account needed. Add Usenet, DC++ hubs, Easynews, torrents or Soulseek if you have them, and it
  checks them all and picks the best copy.
- **Automatic search.** Every few hours it quietly looks for the issues you want most, new releases first, and
  downloads the best copies it finds. You set a daily limit, and it keeps an eye on your disk space. It can swap your
  old scans for digital copies too, and tells you after each run what it got and what it couldn't find.
- **New releases, caught as they land.** With Usenet switched on, new digital releases of your Wanted issues
  are picked up within minutes of appearing.
- **Whole runs in one go.** When someone is sharing a complete run, Bag & Board takes the lot from them: one
  search, a few seconds, dozens of issues.
- **Smart picks.** It prefers clean digital releases and the best-quality files, skips trades when you want
  single issues, and never tries a broken download twice. Tell it words or sizes to leave out, and it does.
- **Changed your mind?** Cancel any download from the queue while it's still on its way.
- **Any name it goes by.** Give a series its other names and Bag & Board searches those too. One file holding
  issues 1 to 4? It knows, and counts all four.
- **Upgrades.** Swap scans for digital editions when they turn up.
- **Variant covers.** Hunt down the variants you haven't got and keep them beside the issue they belong to. Bag & Board can tell you what
  each one is called, and which ones you're still missing.
- **Connecting covers, connected.** Some variants are pieces of one big picture, spread over several issues. Bag & Board
  finds the pieces you have, matches their edges and shows you the whole thing. It can hunt down the pieces you're missing, and save the picture too.
- **Hidden covers, found.** Some comics come with two, three, even seven covers tucked inside. Bag & Board spots
  them, even when the file name keeps quiet about it, you pick your favourites, and they join your variants. Or open any
  comic with "Extra covers…" and pick them yourself. The comic itself stays exactly as it was.

### Everything filed, nothing touched
- **A check-up for old comics.** Set it going and Bag & Board reads through your whole library, quietly, and tells you which
  comics have bad or missing pages. One click looks for a better copy, and it slips into the damaged one's place.
- **Automatic filing.** Downloads land in the right series folder with tidy, consistent names.
- **Your files stay yours.** Comics are moved and renamed, never repacked or altered.
- **Undo anything.** Every filing, rename and import is in Filing history and can be reversed.
- **A drop folder.** Got comics from somewhere else? Drop them in and they're matched and filed for you.

### Discover and read
- **Explore.** Follow a writer, an artist, a character or a team across your whole collection, and see what
  you're missing.
- **Story arcs and reading lists.** Build a reading order and see at a glance which parts you have.
- **Read right in your browser,** on your computer, tablet or phone. Pick up where you left off, even when one
  file holds several issues. Fancy a re-read? Reset an issue, or the whole series, and start afresh.
- **Bring your favourite reader app.** Bag & Board serves your collection over OPDS, which most comic reader
  apps understand, with folders for publishers, franchises and hero families.
- **Releases.** A weekly look at what's coming out for the series you collect, and **Coming up**: when the next issue of
  each one is due, announced or worked out from its usual rhythm. Turn on the second source in
  **Settings → ComicVine** to see comics before ComicVine lists them.

### Peace of mind
- **Nightly backups** of your catalogue, kept for a month.
- **Notifications** when downloads finish or need your attention.
- **Coming from Mylar?** Bring your series, statuses and settings over in one click.

---

## Getting started

**All you need to sign up for is a free [ComicVine](https://comicvine.gamespot.com/api/) API key.** That's where the
series, issues and covers come from, so it's the one account Bag & Board can't do without. Downloads work straight
away through GetComics, with no other accounts, subscriptions or download programs.

Bag & Board runs on **Windows, Linux and macOS** with Python 3.10 or newer, plus a small tool for opening `.cbr`
comics. Set up your system first, then follow the four steps below.

### On Windows
- Install [Python](https://www.python.org/downloads/) and [WinRAR](https://www.win-rar.com/), which opens `.cbr` comics.
- Start Bag & Board by double-clicking **`start.bat`**. To start it with Windows, put a shortcut to `start.bat` in
  the folder that opens when you run `shell:startup`.

### On Linux
- Install Python and `unrar`, which opens `.cbr` comics. On Ubuntu or Debian: `sudo apt install python3 unrar`.
  It has to be the real `unrar`, not `unrar-free`; Debian keeps it in its non-free section.
- Start Bag & Board with **`./start.sh`**. To keep it running and start it when you log in, save this as
  `~/.config/systemd/user/bagandboard.service`, with your own folder in it, then run
  `systemctl --user enable --now bagandboard`:

  ```ini
  [Service]
  ExecStart=/home/you/bag-and-board/start.sh
  Restart=on-failure

  [Install]
  WantedBy=default.target
  ```

### On macOS
- Install [Python](https://www.python.org/downloads/macos/). For `.cbr` comics, get "RAR for macOS" from
  [RARLAB](https://www.rarlab.com/download.htm) and copy its `unrar` into `/usr/local/bin`.
- Start Bag & Board by double-clicking **`start.command`**, or with `./start.sh` in the Terminal. The first time,
  macOS may ask you to allow it: right-click the file and choose Open. To start it when you log in, add
  `start.command` under System Settings → General → Login Items.

### Then, everywhere
1. Copy `config.ini.example` to `config.ini` and fill in your ComicVine key and the folders where your comics live
   (`~/Comics` is fine on Linux and macOS). You can leave the rest as it is.
2. Start it, and open <http://localhost:8095>.
3. Add your series from **Library**, or use **Settings → Library → Import from Mylar** to bring everything over.
4. Mark what you want, and let the fun begin.

**On your phone or tablet too?** Add `listen = network` under `[app]` in `config.ini` and open
`http://<your computer's name or address>:8095` from any device at home. There's no login, so only do this on a
network you trust.

### More places to search, if you want them

GetComics is all you need to get going. These are optional extras, and each has its own switch in
**Settings → Connections**:

- **Usenet** is the best one to add first. You'll need an account with a Usenet provider, an indexer that speaks
  Newznab, and [SABnzbd](https://sabnzbd.org/) to do the downloading.
- **DC++ hubs** are great for older comics and whole runs. Install [AirDC++](https://airdcpp.net/), turn on its Web
  Server and put its login under `[airdcpp]` in `config.ini`. There's no macOS version yet, but it can run on another
  computer at home: share your downloads folder between the two, and put the name AirDC++ knows it by in
  `staging_dir` under `[airdcpp]`.
- **Easynews** needs an Easynews account, and nothing else.
- **Torrents** need [Prowlarr](https://prowlarr.com/) (or Jackett) to search with and
  [qBittorrent](https://www.qbittorrent.org/) to download with, its Web UI switched on. Bag & Board copies the finished
  comic and leaves the torrent alone, so seeding carries on as you've set it. Automatic search won't use torrents
  unless you say so.

- **Soulseek** needs only a name and a password, typed in Settings: a name nobody has yet makes a new account. Use one
  just for Bag & Board (a name can only be logged in once) and a password you use nowhere else, because Soulseek sends
  it unprotected. Nothing of yours is shared until you pick folders to share; plenty of people only send to those who
  do. Forwarding the port (2244) in your router lets you reach more people. Automatic search won't use Soulseek unless
  you say so. Someone with 20 or more others waiting ahead of you is left out for a day, and the comic is searched for
  again.

### Cover names, if you want them

The [Grand Comics Database](https://www.comics.org/) knows what an issue's variant covers are called, and offers its
whole database as a download with a free account. Get the SQLite one, unzip it (it's big: about 7 GB), and give its path
in **Settings → ComicVine → Cover names**. Bag & Board reads the names for the series you have, usually in under a
minute, and keeps them. Then an issue's variants page says what each cover is called and which you haven't got.

[Metron](https://metron.cloud/) has pictures of many of them, mostly for comics from 2015 on. With a free account, make an
API token on your profile page there and paste it in **Settings → Connections → Metron**: an issue's variants page then
also shows pictures of covers you may not have.

Under each of those, **Find and add…** opens Yandex's image search for a bigger copy in a new tab. Paste, drop or give the
address of the one you like, and it's saved as a one-page comic in the series' `Variants` folder, named like the others and marked `(cover only)`.
Bag & Board looks first whether someone already shares it.

## Keeping things safe

Your catalogue is backed up every night to `data/backups`. To restore one, stop the app, copy the backup over
`data/app.db` (keep the old one aside), and start it again. Backups include the logins you've saved in Settings,
so keep that folder private.

## For tinkerers

Bag & Board is plain Python with no extra packages to install. (With [Pillow](https://pypi.org/project/pillow/)
installed, it makes small cover thumbnails so pages load faster.) Run the tests with:

```
python tools/run_tests.py
```

`python tools/smoke.py` starts the app with made-up comics and tries its main features. GitHub runs both on Linux,
macOS and Windows with every push.

## Thanks

The list of franchises and hero families was researched with the
[Grand Comics Database](https://www.comics.org/), and cover names come from it too. It is shared under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).

About half of the icons were drawn for this app; the others are recoloured from [Phosphor Icons](https://phosphoricons.com/)
(MIT licence, kept in `static/icons.svg`).

Pictures of missing variant covers come from [Metron](https://metron.cloud/), run by volunteers.

## Licence

Bag & Board is free to use, change and share under the [MIT licence](LICENSE). The one exception is the franchise list,
`franchises.json`, which stays under CC BY-SA 4.0 like the database it was researched with.
