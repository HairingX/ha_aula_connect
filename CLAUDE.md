# Conventions for this repository

A Home Assistant integration, installed through HACS, for the Danish school and institution
platform Aula: the children's presence, calendars, weekly plans, birthdays, messages and
notifications as sensors, binary sensors and calendars, logged in through MitID. Aula itself -
the login and the API - is modelled by the `aula_connect` library; this repository only turns it
into Home Assistant devices and entities. How and why it is built as it is: `docs/design.md`.

## The division of work

Agreed with the owner, and broken only where the owner has approved it:

- This integration delivers facts; it never decides what is shown, or when. It reads Aula, parses
  its raw values and combines its answers into facts a client uses as they are: whether a child
  came on a day and when, has gone and when, is sick, absent or on a trip; whether a day is a
  school day, closed and by what, a vacation or a weekend; what may be changed and why not. Every
  fact is whole: all that belongs to one state is sent together, for the date it is about, null
  where it is not known, and never a field that is true only when combined with another. Every
  client then shows the same thing without rules of its own.
- What is shown is the client's: which child, which day, when to move on to the next one, the
  words and the layout. A client asks for a child and a day; the integration answers for that day
  and never assumes the day is today or picks one for it. Only the entities, which are today by
  Home Assistant's nature, are of today, made by the same functions as the API's facts.
- Aula's quirks are absorbed here: a leftover from another day, a value that means one thing
  only beside another. When Aula changes, the library or this integration changes, and the API
  stays the same: it is designed to last for years, not grown.
- A value Aula sends that is not known - a new status, say 25 - is sent as unknown, never
  guessed, and raised once as a repair issue naming the field and the value, so it is found and
  mapped.
- The library parses Aula's shapes into typed values, keeping unknown apart from none; this
  integration combines them into facts, one function per fact.

## This integration

- Responses captured from a real Aula account hold children's personal data, and are never
  committed.
- MitID and Aula credentials and tokens are never logged, and never in diagnostics.
- It is a new integration under the domain `aula_connect`, replacing `HairingX/aula` (the domain
  `aula`, which other integrations use too): nothing is taken over from an installation of it,
  which is set up anew. An existing installation of this one keeps its entities: a unique id is
  the name the entry was set up under (`entity_prefix`), the entity's key and, for a child's or a
  parent's entity, Aula's id of the child or of the parent's profile at the institution, never a
  name Aula may change; changing one is agreed with the user first, and an entry brought up to
  date moves the entities it had to it.
- The README names every entity and attribute, and a test holds it to them.
- Aula is asked as little as it can be: its notifications, read every 5 minutes, say when to
  read the rest, and what is read only when looked at - the news, the albums, the contact lists -
  has a coordinator of its own that reads only while a websocket subscription listens, kept in
  memory for every subscriber alike. A child's planned coming and going and who may fetch it are
  read the same way, while subscribed to - and while a child's days are subscribed to, for their
  weeks and, once a day, the hours and calendar of up to nine weeks ahead of them that a break of
  those days reaches - once a quarter of an hour old; today's and tomorrow's plans and the registered vacations
  are read once a day too. The children's
  presence is read by their institution's hours and their own day. After a change made in Aula, only what it touched is read again, in the
  background, and the answer does not wait for it.
- The websocket API's data is sent by subscriptions, Home Assistant's own pattern: at once, then only what
  changed, shaped by the rights of the user subscribing, checked anew at each subscription; each
  ends with `{"ended": true}` when the entry is unloaded, and none outlives a reload. No command is
  kept beside the one that replaced it.
- Unread is the only concept: an item is unread while Aula has a badge of it, as Aula counts
  only badges, its badge and alert one item, and one function per kind of notification makes them into the ids of what
  is unread, for the entities, the events, the websocket commands and the counts alike; Aula's
  Gallery and Album are one kind. A thread is the one exception: it is unread by its own read
  mark. There is no "new": no timer, nothing that "appeared". A notification's fields are read
  from the library's model of it, never by their name.
- A login may belong to a person. Its options give that person's user, its owner, a set of
  rights, and everyone else - other users, a shared screen's user, automations - the shared set; a script
  or an assistant acts as the user who starts it or speaks to it, as Home Assistant gives it that
  user's context. A login that belongs to no one has the shared set alone, for everyone.
  Everything can be shared, but marking seen or clearing notifications without seeing what is
  unread. The children's days are no right: every
  user reads them. Every websocket command and action takes its right, as Home Assistant's own
  mechanisms are the only lock: no detection or guessing beyond them. What is unread is
  shown only with the right to see it. Entities, which every user reads, follow the shared set: what is not shared is no entity,
  and what no set has is not read from Aula. A child is left out by disabling its device; two
  logins' entities of the same child are disabled by hand.
- It changes things in Aula only where the user asking has the right to that kind of change, and
  only on a user's explicit action - an action called, or a websocket command a client sends for
  the user: reporting a child sick and taking it back,
  registering and deleting a vacation, answering a vacation request, planning when a child comes
  and goes (`plan/save`, whose way home is `exit_type`, as `type` is the message's own) and
  ending a repeat of it, adding and deleting a name to fetch the children, answering an
  invitation and booking, moving and declining a meeting's time for a child, replying in a thread -
  which marks it read to the reply and deletes the notifications of its messages, once the reply
  has gone - marking a post or an album's pictures seen, marking a thread read, and clearing the
  notifications of a part of Aula. The one exception is the pictures, marked as Aula marks them:
  a picture a client opens is marked seen, and an album opened has its own notifications
  deleted. Each is
  sent once, never from a coordinator's poll and never retried. A change refused before or as
  it was sent (`not_sent`) is not read back; where one went out without a good answer, what it
  did is read back and said, with the check made when it was sent; where that cannot be read, the
  error says so with the change's id, and a check made again later by that id reads it back
  from what was kept of it, or answers unknown where only it can tell. Deleting a name who fetches and declining a meeting read back
  through their refusal (`Prepared.refused`).
  Nothing is sent without an explicit
  thread. Reading Aula as it answers and probing the services Aula's widgets log in to are an
  administrator's alone, and only read: a probe never reads an address whose name tells of a
  change.
- The library does not hold a plan to the institution's hours, its closed days or the child's
  vacations: Aula Connect reads them anew before a plan is saved and refuses a day or a time
  they keep out, as Aula's portal does; the right `presence_plans`, added to an owner's chosen
  rights by the entry's migration, is the shared set's only where chosen.
- An invitation is answered, and a meeting's time booked, moved or declined, as Aula's portal does
  it, the library refusing before sending what the portal would not send; a time taken meanwhile is
  `slot_taken`. The right `event_answers`, added to an owner's chosen rights by the migration to
  minor version 8, is the shared set's only where chosen. After such a change the calendar's
  events and the notifications are read again in the background, and the event the unread items kept
  is forgotten, to be read anew; none of Aula's notifications is deleted for it.
- Everything the websocket API sends, an action responds with too, with the same right, but the
  contact lists: Home Assistant saves an action's response in a trace on disk, and other families'
  contact details are never on disk. A post is read alone (`posts.getById`), which may tell Aula
  it was read, only by the action `get_post` a user calls; nothing automatic reads one - no
  coordinator, no subscription, not the unread items.
- The messages are read only for a user with the right to read them, and a thread marked
  sensitive never: Aula asks for it to be read in Aula alone. Everything is shown as Aula's own app
  shows it to the family, names of other guardians and children included: in the messages, the
  pictures, the news and the contact lists. Only the diagnostics, which are handed to others, take
  out every name, id, contact detail and text. The contact lists are read when asked, with what
  each guardian lets Aula show, and kept in memory a week at the most, forgotten at a reload: never
  on disk or logged, and in the diagnostics only pseudonymised, as every answer is.
- The gallery's pictures go to clients at Home Assistant's own addresses, signed for the user
  they are given to and the same while Aula keeps the picture, so that each browser keeps a
  picture a week; Home Assistant reads it from Aula when it is opened, with the right to see the
  pictures, and keeps nothing of it but Aula's link, in memory. Aula's links to pictures are
  never logged. What is attached to a post or a message, and a gallery's video, is passed on the
  same way, with the right to what it belongs to, as are the pictures Aula has of people, which a
  browser is told to keep nothing of where they are a contact list's; only the types of a list are shown at Home
  Assistant's address, any other file is only saved, as a page there would run with the user's login.
- What it remembers of a family - the days a child was sick, the thread written in and the days
  written, what is important ticked done, the things ticked packed each day, the times and the
  name who fetched it each day read was planned with, to tell those used most, the record of
  each date Aula's overview of a child was dated to - its status, times and when it was read, never
  the comment or the location - and the dates a lesson was held - is in a private Store per entry, kept
  60 days and removed with the entry. A tick is never told to Aula, and takes no right: every user
  ticks, the children too. The ids of the notifications seen, never their
  text, are in another private Store per entry, removed with it, so that each item Aula notifies
  of fires its event once, across restarts.
- The websocket commands, the actions and the entities are a public API, described for any
  client in `docs/design.md` and the README, which names a ready-made client in its quick start
  alone. A change to one is a change to that API, made on purpose and labelled
  `breaking-change` where it breaks it, as installed clients and automations rely on it.
- The library developed alongside it is `aula_connect`, listed in `pyproject.toml` for test
  builds and CI.
- The code is GPL-3.0-or-later, as the Aula integration it comes from.

<!-- BEGIN HairingX/workflows: shared; edit it there -->
## Shared by every integration

This section, the workflows and the release tools are the same in every Home Assistant
integration of the owner. They come from `HairingX/workflows`: the workflows in `.github/` are
copies of its template, which call its reusable workflows and actions at `@v2`, and this section
is a copy of its `ha/template/CLAUDE.md`. The tests check that the copies agree; a change to any
of them is made there, released, and synced into every repository with its
`common/tools/template.py sync ha`. What is this repository's own is above this section.

## Comments and docstrings

Based on PEP 8 (Comments), PEP 257 (Docstring Conventions) and the Google Python Style Guide
(3.8 Comments and Docstrings).

**Docstrings describe the unit's own contract, and nothing else.**
- Every public module, class, function and method has one.
- The first line is a one-sentence summary. Add more only when a caller needs it: arguments,
  return value, exceptions raised, side effects, invariants.
- Use Google style sections (`Args:`, `Returns:`, `Raises:`) only when they say something the
  signature and type hints do not. Never repeat types; the hints carry them.
- Describe what the unit does, not who calls it, how other classes use its data, or where its
  result ends up. That knowledge belongs to those other units and goes stale here.

**Comments explain why, never what.**
- Write one only where the code cannot say it: a protocol quirk, a non-obvious constraint, the
  reason for an order of operations.
- No history: no "used to", "previously", "the old code", "this was a bug". Version control
  holds history; a regression test's name holds the reason it exists.
- No references to other files, classes, line numbers or design-document sections. They rot the
  moment the other side changes.
- No commented-out code. No TODO without an issue reference.

**Keep them short.** A comment longer than a few lines is design rationale; it belongs in
`docs/`, where it can cover several modules at once.

**Tests.** The test name states the behaviour. Add a docstring only when the reason is not
obvious from the name - one or two lines, no narrative.

## Conventions

- All documentation, comments and commit messages are in English.
- pyright strict must report 0 errors (`pyright`); the configuration is in `pyproject.toml`.
  No `# type: ignore` and no rule turned off: where Home Assistant's own types force a choice,
  take the typed route (`_attr_` values rather than overridden properties).
- The tests are pytest with pytest-homeassistant, Home Assistant's own test harness, in
  `tests/`, and cover every line of the integration; the build fails below 100%. Tests that need a real device are marked
  `live`, skip themselves without one, and never run in CI.
- A repository on its way to this standard says so under `[tool.hairingx-workflows]` in
  `pyproject.toml`: `transition` says why, and `coverage` the percentage its tests must reach
  meanwhile; pyright, still strict, may leave the files listed in `[tool.pyright] ignore`
  unchecked. Every run warns while it lasts. Each pull request raises the coverage and takes
  files off the list, never the reverse, until the transition is removed.
- Every problem found gets a test that fails without the fix.
- A test fails when Home Assistant reports this integration using something deprecated.
- Test tools, Home Assistant and the libraries are pinned in `requirements-test.txt`:
  `pip install -r requirements-test.txt`. They need the Python the pinned Home Assistant
  requires, on Linux or WSL; the tests set it up from what Home Assistant states on PyPI.
- The requirements follow hassfest's rules for a custom integration, which shares Home
  Assistant's Python environment, and the tests enforce them: a package Home Assistant itself
  installs is not listed; one Home Assistant's own integrations pin is required at a minimum
  version that admits theirs, and the tests run Home Assistant's version; any other is pinned
  with `==`, and the tests run that version. `requirements-test.txt` pins what the tests run.
  `hacs.json` names the zip after the domain, and requires the oldest Home Assistant the
  integration supports, no newer than the one pinned. The tests run on both: where `hacs.json`
  names an older one, they run pyright, the tests and the requirements' rules again with it,
  with the harness made for it and its own integrations' pins, each on the Python it requires.
  It is raised only when the integration needs something newer; the harness exists from Home
  Assistant 2026.11.0, the oldest the tests can run.
- `quality_scale.yaml` states every rule of the Integration Quality Scale, with a reason for each
  exemption and each rule not yet met; the tests check it.
- Translations live in `translations/en.json` and `translations/da.json`, which hold the same
  keys, as the tests check; icons in `icons.json`, by translation key.
- No real IP addresses, hostnames, serial numbers or email addresses in tracked files. Examples
  use the documentation ranges, such as 192.0.2.0/24.

## Keeping up with Home Assistant

Best practice is what Home Assistant and HACS require and recommend now; it moves with every
release. After any change to the integration or to the libraries it uses:

1. Test against the newest Home Assistant release: Dependabot proposes each release of
   pytest-homeassistant, released with the Home Assistant of the same version, and the update
   is merged by itself
   when every check passes; one made for a Home Assistant beta is closed. When a check fails,
   the integration follows Home Assistant in that pull request, which is assigned to the owner:
   a deprecation Home Assistant reports fails the tests. Where following it takes something the
   oldest Home Assistant in `hacs.json` lacks, raise `hacs.json` with it.
2. Read the Integration Quality Scale rules and HACS's publishing requirements again, and bring
   `quality_scale.yaml` up to date.
3. Read the Home Assistant developer blog since the last check for changes to what integrations
   do.
4. Run the live tests against a real device, where the integration has them.

## Releasing

**The manifest in the repository always says `0.0.0`, and the draft release is never published
by hand.** HACS installs the zip a release carries (`zip_release` and `filename` in `hacs.json`),
and only Release builds it: it writes the release's version into the manifest on the runner,
and refuses a zip whose manifest says anything else. Nothing is committed by a release: the
tested commit is tagged, and the version exists only in the tag and the zip.

1. Merge pull requests into `main`. Release Drafter keeps a draft release proposing the next
   version: a minor bump for the label `breaking-change` or `minor`, a patch otherwise.
   **A new major version is never worked out**, as a label placed wrongly must not release one;
   type it into Release as the override.
2. Wait until the Release Drafter run on `main` has finished. Release refuses a draft that is not
   up to date with `main`.
3. Show the maintainer the draft's notes and its version, and get explicit approval before
   running Release.
4. Run the **Release** workflow from the Actions tab, on `main`, and choose **release
   candidate** or **final release**. It works out the version: the next release candidate of the
   open series (`0.2.0rc1` -> `0.2.0rc2`), or the final release that ends it (`0.2.0`); a draft
   naming a higher version starts a new series. Type a version only for a new major, or to
   override one worked out wrongly: canonical PEP 440, of the kind chosen.

Release refuses any version not higher than every version released, and a version with no pull
request merged since the release before it - for a final release, the final release before it.
It runs the tests and the hassfest and HACS validation on the exact commit it releases, builds
the zip from that commit with the manifest's version set and checks it, tags that commit, and
publishes the GitHub release with the zip, marked as a pre-release where it is one; HACS offers
a pre-release only to those who switch beta versions on, and then the newest one.

A release candidate's notes are written by GitHub from the pull requests merged since the
previous release candidate or final release, grouped by label as `.github/release.yml` says, and
the draft is kept. A final release's notes are the draft's, and the final release deletes the
draft. To change what a release says, change the pull requests: the title is the line, the
labels decide the section.

If publishing fails part-way, **Re-run failed jobs** resumes it: it accepts the tag it pushed on
the same commit, removes a draft an interrupted upload left behind, and uploads the zip to the
release it already created. **Re-run all jobs** is refused once the version is tagged.

The libraries come from PyPI at the version the manifest pins. **Release a library first**, then
pin its version here in the manifest and `requirements-test.txt`.

Actions are referred to by their major version where they publish one. Dependabot proposes each update of the test tools once it is three days old, all
that are no new major version in one pull request a week, and **Merge Dependabot's updates**
merges it once every check passes, then updates the release draft. It assigns the owner only an
update that needs them: a new major version, or one a check fails. The actions are the
template's, kept up to date in HairingX/workflows.
Packages Home Assistant decides, and the owner's own libraries, are left out.

## Testing a branch on a real Home Assistant

HACS installs only releases, pre-releases and the default branch. To try a development branch
on a real Home Assistant, run the **Test build** workflow from the Actions tab on that branch:

1. It tests and validates the branch's commit, then publishes it as a pre-release such as
   `v0.1.0b57`: the next release's version - the draft's, or the patch after the last release
   when there is no draft - with `b<n>` the number of its run, or higher, so that a new test
   build is always higher than any before it and HACS offers it as an update. The branch's
   commit is tagged; the version and the libraries are set only in the zip the pre-release
   carries.
2. Where a library listed under `[tool.hairingx-workflows] libraries` in `pyproject.toml`
   has a branch of the same name, the test build requires that branch's current commit, from
   GitHub; otherwise the version the manifest pins. Home Assistant then checks that requirement
   at every start, so it must reach GitHub.
3. In Home Assistant, switch beta versions on for this repository in HACS, and install the test
   build. Switch them off and install the latest release to go back.

A new test build of a branch replaces its previous one, and closing the branch's pull request or
deleting the branch removes them. Test builds never count as releases. Development branches are
tested the same way in CI: with the libraries' branch of the same name, where they have one, in
place of their pin in `requirements-test.txt`. The pin checks are skipped then, as a library
built from a branch is no release; instead, the check "Libraries released and pinned" fails until
the library is released, pinned here and its branch deleted. Such a pull request is opened as a
draft, which the check skips, and marked ready once the library is released and pinned; from then
on the check runs on every push. It is required on `main`, and GitHub merges no draft, so nothing
is merged or released that points at unreleased code.

## Branches and pull requests

- Every change goes through a branch and a pull request: `main` takes no push. The ruleset in
  `.github/rulesets/main.json` enforces it, with the checks "Tests and type check", "Hassfest",
  "HACS" and "Libraries released and pinned" required; its only bypass is the owner's, and only
  for merging a pull request. A change to what a user gets - the integration's code or
  documentation - comes with its tests.
- Name every branch by the kind of change, as the release draft's labels follow the name;
  `.github/rulesets/branch-names.json` refuses any other name. `feature/<what>` is labelled
  `feature request`, `fix/<what>` is labelled `bug`, `docs/<what>` is labelled `documentation`,
  and `chore/<what>` - CI, tooling, anything that stays in the repository - is labelled `chore`.
  The release notes list features and fixes; documentation, chores and Dependabot's
  `dependencies` are left out. A change to what a user installs, such as a new library pin, is a
  `fix/` or a `feature/`, never a `chore/`.
- A pull request's text describes only its own change: what it does and how it was tested. Never
  releases to come, merge order, or other repositories.
- Put `breaking-change` on a pull request that breaks the API - a `feature/` or `fix/` one, as a
  chore is left out of the notes - and `minor` on one that needs a minor bump; both give a minor
  bump, and a patch is the default. No label gives a major.
<!-- END HairingX/workflows -->
