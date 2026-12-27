# Franchises — research and design proposal

2026-12-27. **Status: proposal, waiting for Frank's decision. No app code written.**

## What Frank asked for

A "franchise" grouping above series and publisher, so Star Trek at Gold Key, Marvel, DC, Malibu and IDW is one thing,
and Marvel's Star Wars comics can be told apart from Marvel's X-Men comics.

Success means: one click shows everything in a franchise whoever published it; new series are sorted by themselves;
a wrong guess can be corrected once and stays corrected.

## Summary

- **Source:** the Grand Comics Database (GCD) was the best title source found, and Frank downloaded its dump.
- **Method:** rules on a series' title, publisher and start year, from a starter list shipped with the app. The
  database was used to research the list; the app doesn't need it.
- **Draft list:** 187 franchises, in `2026-12-27-franchises-starter.json`.
- **On Frank's 1,487 series:** 554 fall into 105 franchises. Star Trek 77 series from 5 publishers, Star Wars 55 from 5.
- **Recommended:** outside brands and self-contained worlds are franchises. X-Men, Batman and the rest of the shared
  Marvel and DC universes are not.

## 1. Data sources

| Source | What was found | Verdict |
|---|---|---|
| **Grand Comics Database** | Full dump, dated 2026-12-15, 7.4 GB as SQLite: 235,178 series (110,455 in English), 2,642,177 issues, 17,813 publishers. Needs a login and acceptance of the licence. | **Used for the research** |
| **ComicVine** | The app's current source. Non-commercial use, 200 requests per resource per hour, and "Do not edit, manipulate or reproduce on any other medium". Tags some issues with franchise "concepts". | Too slow for bulk; no bulk pull was made |
| **Metron** | Account needed; 20 requests a minute, 5,000 a day. Its public code has "universe" and "imprint" but no franchise field. Data licence, size and any bulk download: **not found** (the site blocks automated reading). | Not used |
| **Wikidata** | Open queries, no account. Only 2,560 items carry a GCD series id. Lists 4,108 media franchises with aliases. | Too thin for titles; used to cross-check names |

**Licence.** GCD's download page (read in its public website code, since the site refuses automated reading) links to
the vote "Upgrade Data License to CC BY-SA 4.0". It says private use isn't restricted and public use needs credit and
links. So the dump stays out of this repository. The starter list was written by hand and holds no GCD records.

> The counts in sections 2 and 3 were worked out from data of the [Grand Comics Database](https://www.comics.org/),
> used under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/); those tables are shared on the same terms.

## 2. What the titles show

**Counting repeated words alone doesn't work.** Among US titles, 15,391 phrases turn up on four or more series from two
or more publishers. "Star Trek" and "Flash Gordon" are there, but so are "the last" (73 publishers),
"Free Comic Book Day" (83) and "world war".

**GCD's story labels do work.** GCD names the feature each story belongs to. Ranking those labels by how many publishers
used them gives a much cleaner list, and finds series whose titles hide the franchise:

- Star Wars: *Kanan*, *Poe Dameron*, *Chewbacca*, *Return of the Jedi Weekly*
- G.I. Joe: *Cobra*, *Duke*, *Destro*, *Snake Eyes*
- Tarzan: *Lord of the Jungle*
- Power Rangers: *Ranger Academy*
- Conan: *The Cimmerian* books

**Other signals.** Series notes mention a licence only 57 times in 17,977, so they are no use. Publisher and start year
don't identify a franchise, but they settle name clashes. ComicVine's concepts are right where present: all 13 of
Frank's series tagged Star Trek and all 10 tagged Star Wars were also found by title. But issue details are stored for
only 381 of his 1,487 series.

### Ranked list

English-language series matched by the rules, including reprints and collected editions. "Publishers" counts US ones,
roughly (by the first word of the name). "Yours" is Frank's catalogue.

**Outside brands** (film, TV, toys, games, books, newspaper strips): top 45 of 133

| # | Franchise | Series | Publishers | Years | Yours |
|---|---|---|---|---|---|
| 1 | Star Wars | 917 | 23 | 1977–2027 | 55 |
| 2 | Disney Ducks & Mice | 420 | 20 | 1930–2027 |  |
| 3 | Transformers | 391 | 10 | 1984–2026 |  |
| 4 | Star Trek | 383 | 13 | 1967–2026 | 77 |
| 5 | Teenage Mutant Ninja Turtles | 313 | 14 | 1984–2026 |  |
| 6 | G.I. Joe | 301 | 11 | 1967–2026 |  |
| 7 | Peanuts | 288 | 24 | 1952–2025 | 1 |
| 8 | Judge Dredd | 206 | 9 | 1981–2026 | 24 |
| 9 | Buffy the Vampire Slayer | 197 | 4 | 1995–2023 | 1 |
| 10 | Conan | 195 | 8 | 1970–2026 | 8 |
| 11 | Alien | 191 | 12 | 1979–2026 | 15 |
| 12 | Doctor Who | 179 | 5 | 1964–2026 | 3 |
| 13 | Godzilla | 173 | 7 | 1976–2026 | 1 |
| 14 | Red Sonja | 153 | 6 | 1977–2026 | 1 |
| 15 | Masters of the Universe | 142 | 11 | 1982–2026 |  |
| 16 | Predator | 134 | 5 | 1989–2027 | 7 |
| 17 | The Simpsons | 131 | 7 | 1990–2026 | 5 |
| 18 | Tarzan | 127 | 21 | 1929–2026 | 1 |
| 19 | My Little Pony | 126 | 5 | 2005–2026 |  |
| 20 | Dungeons & Dragons | 123 | 9 | 1985–2026 | 2 |
| 21 | Power Rangers | 121 | 8 | 1994–2026 | 1 |
| 22 | Rick and Morty | 98 | 2 | 2015–2026 | 36 |
| 23 | Looney Tunes | 94 | 10 | 1941–2025 | 1 |
| 24 | Army of Darkness / Evil Dead | 93 | 6 | 1992–2026 |  |
| 25 | Robotech | 93 | 7 | 1984–2023 |  |
| 26 | Sonic the Hedgehog | 93 | 4 | 1991–2026 |  |
| 27 | Dennis the Menace | 92 | 18 | 1950–2026 |  |
| 28 | Dick Tracy | 89 | 29 | 1933–2026 |  |
| 29 | Flash Gordon | 87 | 21 | 1943–2026 | 2 |
| 30 | Ghostbusters | 87 | 5 | 1987–2026 |  |
| 31 | Planet of the Apes | 79 | 7 | 1970–2026 |  |
| 32 | Battlestar Galactica | 79 | 7 | 1978–2019 | 2 |
| 33 | Popeye | 79 | 29 | 1930–2024 |  |
| 34 | Pokémon | 78 | 4 | 1998–2026 |  |
| 35 | Terminator | 75 | 10 | 1986–2026 | 3 |
| 36 | Scooby-Doo | 72 | 9 | 1970–2025 |  |
| 37 | Zorro | 66 | 14 | 1952–2026 |  |
| 38 | Street Fighter | 65 | 8 | 1993–2026 |  |
| 39 | The Muppets | 64 | 6 | 1978–2026 |  |
| 40 | James Bond | 63 | 8 | 1981–2025 |  |
| 41 | The X-Files | 62 | 6 | 1995–2026 | 2 |
| 42 | John Carter of Mars | 59 | 5 | 1953–2024 | 11 |
| 43 | The Green Hornet | 58 | 6 | 1940–2026 |  |
| 44 | Adventure Time | 58 | 2 | 2012–2026 |  |
| 45 | The Lone Ranger | 57 | 7 | 1939–2019 |  |

**Self-contained worlds** (not part of a shared superhero universe): top 25 of 48

| # | Franchise | Series | Publishers | Years | Yours |
|---|---|---|---|---|---|
| 1 | Archie | 524 | 20 | 1942–2026 | 3 |
| 2 | Vampirella | 258 | 10 | 1969–2026 | 1 |
| 3 | Hellboy | 248 | 5 | 1994–2026 | 43 |
| 4 | Grimm Fairy Tales | 231 | 1 | 2005–2026 | 1 |
| 5 | Lady Death | 152 | 6 | 1994–2025 |  |
| 6 | The Sandman Universe | 123 | 6 | 1989–2024 | 16 |
| 7 | Spawn | 81 | 6 | 1991–2026 | 1 |
| 8 | Richie Rich | 81 | 7 | 1960–2012 | 11 |
| 9 | The Walking Dead | 74 | 1 | 2003–2022 | 4 |
| 10 | Grendel | 61 | 4 | 1983–2026 | 7 |
| 11 | Usagi Yojimbo | 57 | 5 | 1986–2026 |  |
| 12 | Groo | 57 | 6 | 1982–2026 | 1 |
| 13 | ElfQuest | 53 | 7 | 1978–2026 | 4 |
| 14 | Watchmen | 51 | 2 | 1986–2026 | 3 |
| 15 | 30 Days of Night | 50 | 3 | 2002–2026 | 1 |
| 16 | Rocketeer | 44 | 7 | 1984–2026 |  |
| 17 | 2000 AD | 43 | 1 | 1977–2025 | 7 |
| 18 | The Incal / Metabarons | 43 | 3 | 1988–2023 | 2 |
| 19 | Astro City | 41 | 3 | 1995–2022 | 8 |
| 20 | Locke & Key | 37 | 2 | 2008–2026 | 14 |
| 21 | Warrior Nun | 36 | 5 | 1994–2019 | 10 |
| 22 | Sin City | 33 | 3 | 1973–2021 |  |
| 23 | Black Hammer | 29 | 2 | 2015–2025 |  |
| 24 | Fables | 28 | 1 | 2002–2026 | 3 |
| 25 | Kick-Ass | 26 | 2 | 2008–2026 | 3 |

**Public-domain classics**: all 6

| # | Franchise | Series | Publishers | Years | Yours |
|---|---|---|---|---|---|
| 1 | Dracula | 187 | 57 | 1962–2025 | 1 |
| 2 | Frankenstein | 119 | 45 | 1945–2026 |  |
| 3 | Cthulhu / H. P. Lovecraft | 112 | 27 | 1991–2026 | 15 |
| 4 | Sherlock Holmes | 96 | 26 | 1955–2026 | 4 |
| 5 | Wizard of Oz | 35 | 10 | 1972–2020 | 1 |
| 6 | Alice in Wonderland | 33 | 14 | 1907–2025 | 1 |

These six are a theme more than a brand: 57 publishers have used Dracula, with nothing else in common.

### Hard cases

| Case | Answer |
|---|---|
| *Aliens vs. Predator vs. The Terminator* | A series can be in several franchises. 16 of Frank's are. |
| Alien / Aliens | One franchise, "Alien". The bare word counts only at the start of a title from Dark Horse, Marvel, Titan and the like; *Alien Worlds*, *Alien Legion*, *Resident Alien* are ruled out. |
| G.I. Joe / A Real American Hero / Action Force | One franchise, from 1964 on. An unrelated G.I. Joe comic ran in the 1950s. |
| TMNT, Ninja Turtles, The Last Ronin | Alternative names for one franchise. |
| *Darth Vader*, *Doctor Aphra*, *Han Solo* | Listed as extra titles of Star Wars. |
| *Deathstroke the Terminator* | "Never" words stop it joining Terminator. |
| *The Sandman* (DC, 1974) | A different Sandman; the rule starts at 1988. |
| *Dark Horse Presents*, *Marvel Super Special* | Anthologies stay out: one Star Wars story doesn't make a Star Wars series. |
| Energon Universe | Its own entry; Transformers and G.I. Joe titles keep theirs. |

## 3. How well the rules work

**Against the whole database** (108,546 English comics series; rules saw only title and publisher, plus start year in
the final version). GCD's labels were the answer key, for the 61,500 series that have any.

| | First run | After fixes |
|---|---|---|
| Matched titles the labels confirm | 93.4% | 93.8% |
| Labelled series the rules find | 93.3% | 93.7% |

Read these with care:
- I had seen some of the labels while writing the rules, and the fixes were made from this same test, so neither
  column is a fully independent score.
- "Not confirmed" is mostly narrower labelling, not error (*Little Archie*, "groo the wanderer"). In a random sample of
  80, one was clearly wrong (*Elric: The Dreaming City* under Sandman, since fixed); a few Dracula and Frankenstein
  ones are arguable.
- Series with no labels could not be checked.

Wrong hits found and fixed: *Deathstroke the Terminator*, *Gunslinger Girl* (Dark Tower), *Wolverine: Weapon X Files*,
*Tales of the Batman: Archie Goodwin*, *Penguin Dreams and Stranger Things*, *Angel Catbird* (Buffy).

**On Frank's catalogue** (1,487 series):

| | Series | Franchises |
|---|---|---|
| Outside brands | 313 | 57 |
| Self-contained worlds | 224 | 43 |
| Public-domain classics | 22 | 5 |
| **Any of them** | **554** | **105** |

- Marvel's 247 series split into 55 from outside brands and 192 others.
- 38 of the 105 franchises have just one series of his.
- **Wrong hits:** none clear on reading the matches. Judgement calls: *Baker Street* and *The Baker Street Peculiars*
  under Sherlock Holmes, *Sandman Mystery Theatre* under The Sandman, *Gentleman Cthulhu* under Lovecraft.
- **Misses fixed:** *Wonderland* (Grimm Fairy Tales), the two *Locke & Key/The Sandman* crossovers (Sandman), and
  *The X-Files/30 Days of Night* (30 Days of Night).
- **Still missed:** families not on the list, such as *Elementals* (11 titles), *Clean Room* (4), *True Swamp*,
  *Strange Attractors*, *Haunted Mansion* (Disney).
- The other 933 are mostly DC (275), Marvel (190) and one-off titles, which is right.

I had read his series names before writing the list, so this shows the list fits his shelf, not how it does on a stranger's.

## 4. The main question: is X-Men or Batman a franchise?

| Option | Effect |
|---|---|
| **A. Outside brands only** | Cleanest meaning. 313 series. Hellboy, Strontium Dog and Locke & Key stay ungrouped. |
| **B. Brands and self-contained worlds (recommended)** | 534 series. Hellboy's 43 series and Strontium Dog's 11 come together too. X-Men and Batman stay out. |
| **C. Everything, X-Men and Batman included** | Most complete, least useful: superheroes share books constantly, so nearly every DC or Marvel series would need a judgement call. GCD's labels put X-Men in 469 series that don't have it in the title, and Batman in 702. |

B answers the original complaint: Star Wars comes out of the Marvel pile, and what's left is Marvel's own. Explore already
covers superheroes and teams better, issue by issue. Anyone who wants an X-Men franchise can make one by hand.

The classics ship **switched off**; Frank can turn any on.

## 5. Design

### Storage

| Option | Verdict |
|---|---|
| One "franchise" field on each series | Can't hold crossovers |
| Work it out each time, store nothing | Can't remember corrections |
| **Two small tables (recommended)** | Handles both |

- `franchises`: name, where it came from (starter list or Frank), on or off, and optional title words for ones he makes.
- `franchise_series`: franchise, series, and how: `auto`, `added` by Frank, or `removed` by Frank.

### Sorting series automatically

One new module, `franchises.py`, matches a title, publisher and year against the rules. It needs no internet and no
ComicVine requests; a trial run over all 1,487 series took 0.4 seconds.

It runs when a series is added or imported by any route, when a name, publisher or year is edited, and when the starter
list has a new version. It rewrites only `auto` rows. **Frank's `added` and `removed` always win.**

Rejected: asking ComicVine for each series' concepts (slow, and patchy), and using GCD live (it needs a login, and a
7.4 GB file).

### Correcting by hand

- **Series page:** franchises show as small labels, with an Edit button to add or remove one, or make a new one.
- **Franchise page:** rename it, switch it off, add series, or give a hand-made one title words so future series join.
- Changes go into Filing history and can be undone, like other edits. That needs a new kind of change there, since undo
  today covers series and issue fields.

### The starter list and its updates

A text file in the repository, updated with the app like any other file. Each franchise has a permanent id, so
renaming one keeps Frank's corrections. If an update drops a franchise, his own additions to it are kept.

Rules per franchise: `words` (anywhere in the title), `starts`, `exact` (each can be limited to publishers), `never`, and
`from_year`. The draft JSON shows all of them; it still needs the ids and the on/off setting.

### Where it shows

| Place | What | When |
|---|---|---|
| **Library** | "All franchises" menu beside publisher, including "No franchise"; search finds franchise names | Step 1 |
| **Series page** | Labels, and editing | Step 1 |
| **Explore** | Franchise list, and a page for each: its series by year, publishers, have and wanted | Step 2 |
| **Library** | "Group by franchise" view | Step 2 |
| **OPDS** (reading apps) | A Franchises folder beside Publishers | Step 2 |
| **Reading lists** | "Make a list" from a franchise, by cover date | Step 3 |

Small groups: the menu shows the count beside each name, and franchises with none of Frank's series are hidden.

Left out on purpose: finding franchise series Frank *doesn't* have (many ComicVine requests), franchises inside
franchises (Next Generation under Star Trek), and moving folders on disk by franchise.

### If something goes wrong

- Starter list missing or damaged: the app starts, keeps the last result, and says so in Settings.
- No match: the series simply has no franchise. Nothing is guessed at.
- Removing a series removes its franchise rows; undoing the removal sorts it again and restores his corrections.

### Testing

- Matcher: every hard case above, plus the wrong hits already found, as fixed examples.
- Corrections survive a rename, a list update and a re-sort; undo puts them back.
- Crossovers appear under each franchise, but count once in totals.
- Library filter, series page and OPDS checked against a copy of the catalogue, never the live one.

## 6. Decisions for Frank

1. **What counts:** option B (recommended), A or C?
2. **Go-ahead** for step 1, with steps 2 and 3 to follow.

After that comes a written build plan, then the code.
