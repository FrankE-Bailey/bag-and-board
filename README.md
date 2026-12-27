# Bag & Board

![Bag & Board](static/logo.png)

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
- **Know what you have.** Digital or scan, file size, page quality, and duplicates spotted for you.

### Fill the gaps, the easy way
- **Wanted lists that work for you.** Mark what you're after and Bag & Board goes hunting across the places
  comics are shared: DC++ hubs, Easynews, Usenet and GetComics.
- **Automatic search.** Every few hours it quietly looks for the issues you want most, new releases first, and
  downloads the best copies it finds. You set a daily limit, and it keeps an eye on your disk space.
- **New releases, caught as they land.** With Usenet switched on, new digital releases of your Wanted issues
  are picked up within minutes of appearing.
- **Whole runs in one go.** When someone is sharing a complete run, Bag & Board takes the lot from them: one
  search, a few seconds, dozens of issues.
- **Smart picks.** It prefers clean digital releases and the best-quality files, skips trades when you want
  single issues, and never tries a broken download twice.
- **Upgrades.** Swap scans for digital editions when they turn up.
- **Variant covers.** Hunt down the variants you haven't got and keep them beside the issue they belong to.
- **Hidden covers, found.** Some comics come with two, three, even seven covers tucked inside. Bag & Board spots
  them, you pick your favourites, and they join your variants. The comic itself stays exactly as it was.

### Everything filed, nothing touched
- **Automatic filing.** Downloads land in the right series folder with tidy, consistent names.
- **Your files stay yours.** Comics are moved and renamed, never repacked or altered.
- **Undo anything.** Every filing, rename and import is in Filing history and can be reversed.
- **A drop folder.** Got comics from somewhere else? Drop them in and they're matched and filed for you.

### Discover and read
- **Explore.** Follow a writer, an artist, a character or a team across your whole collection, and see what
  you're missing.
- **Story arcs and reading lists.** Build a reading order and see at a glance which parts you have.
- **Read right in your browser,** on your computer, tablet or phone. Pick up where you left off, even when one
  file holds several issues.
- **Bring your favourite reader app.** Bag & Board serves your collection over OPDS, which most comic reader
  apps understand.
- **Releases.** A weekly look at what's coming out for the series you collect.

### Peace of mind
- **Nightly backups** of your catalogue, kept for a month.
- **Notifications** when downloads finish or need your attention.
- **Coming from Mylar?** Bring your series, statuses and settings over in one click.

---

## Getting started

Bag & Board runs on Windows, Linux and macOS. You'll need Python 3.10 or newer, and a free
[ComicVine](https://comicvine.gamespot.com/api/) API key. To download from the DC++ hubs you'll also want
[AirDC++](https://airdcpp.net/) with its Web Server turned on, or its
[web client](https://airdcpp-web.github.io/) on Linux and macOS. Reading `.cbr` comics needs `unrar`: WinRAR on
Windows, the `unrar` package on Linux (not `unrar-free`), or RARLAB's `unrar` on macOS.

1. Copy `config.ini.example` to `config.ini` and fill in your AirDC++ web login, your ComicVine key and the
   folders where your comics live. Everything else can be set from the Settings page later.
2. On Windows, double-click **`start.bat`** (if Python lives somewhere else on your PC, change its path in that
   file). On Linux and macOS, run **`./start.sh`**. Then open <http://localhost:8095>.
3. Add your series from **Library**, or use **Settings → Library → Import from Mylar** to bring everything over.
4. Mark what you want, and let the fun begin.

Want it on your phone or tablet too? Add `listen = network` under `[app]` in `config.ini` and open
`http://<your PC's name or address>:8095` from any device at home. There's no login, so only do this on a
network you trust.

To start Bag & Board with Windows, put a shortcut to `start.bat` in the folder that opens when you run
`shell:startup`.

If AirDC++ runs on another computer, share your downloads folder between the two and put the name AirDC++ knows it
by in `config.ini`: `staging_dir` under `[airdcpp]`.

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
