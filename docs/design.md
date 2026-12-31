# How Aula Connect is built

Aula Connect turns an Aula login into Home Assistant entities. It talks neither to MitID nor to
Aula itself:

- [mitid_connect](https://github.com/HairingX/mitid_connect) logs in through MitID.
- [aula_connect](https://github.com/HairingX/aula_connect) logs in to Aula with MitID's answer,
  keeps the tokens fresh, and reads Aula's API into typed models. Aula's endpoints and models are
  documented there.
- This repository holds the config flow, the login page, the coordinators and the entities.

The libraries are asynchronous, on aiohttp. Each entry, and each login of the setup, gets a
session of its own from `async_create_clientsession`, with a cookie jar of its own: Aula's and
MitID's cookies are the login's, and must not mix with other integrations' or other logins'.
Home Assistant lets go of an entry's session when the entry is unloaded; a login lets go of its
own when it ends, or when the dialog is closed, which also stops it.

Aula sends some of an institution's local times as UTC. Every Danish institution keeps Danish
time, so the library is told Europe/Copenhagen (`set_time_zone`), once when the integration is
set up, and every date the integration forms - today, a day's start, midnight - is formed in that
zone (`institution_now`, `institution_today`), never in Home Assistant's: a Home Assistant set to
another zone shows the same days as one in Denmark. `aula_connect/info` names the zone
(`time_zone`).

## The entry

An entry is one MitID account. Its unique id is the SHA-256 of the MitID user ID, as the user ID
is a credential and the unique id is shown in places a credential is not. The entry holds:

- the MitID user ID, needed to log in again;
- the access token, the refresh token and when the access token expires;
- `entity_prefix`, the name the user gave the entry, which starts every entity's unique id.

The unique ids keep the name, not the account, so that an entry made unique per account later
(version 2.2) kept its entities. An entity's unique id is that name and the entity's key; a
child's entity's adds the child's Aula id (`AulaChildProfile.id`, the child at one institution),
and a parent's calendar the Aula id of the parent's profile at the institution
(`AulaInstitutionProfile.id`), never a first name or an institution's name, which Aula may
change: a child, a parent or an institution renamed keeps its entities.

An entry of minor version 9 or older keyed these entities on the first name and the institution's
name. Keying them on Aula's ids takes the children and parents Aula lists, so it is done at every
setup, once Aula has been read and before the platforms add their entities, which would otherwise
make new ones beside the old; the entry's migration stops at minor version 9, and the first setup
brings it to 10. An entity on a child's device of the entry is known by the device's identifier,
which holds the child's id, whatever Aula calls the child now; any other entity - on the login's
device, as the releases before the children's devices had them, or on none - by the names Aula
lists now, an entity no entry holds included, as the entry takes it over by its unique id. The
key is the longest of a child's keys the unique id begins with, as `presence_duration` begins
with `presence`. Each entity keeps its entity id, name, area, icon and options, and moves onto
its child's device when the platform adds it. An entity of the entry with a child's key that
cannot be keyed anew - its child or parent no longer listed, or its new unique id another
entity's - keeps its own, and they are logged together, at the setup that brings the entry to
minor version 10 alone; none is removed. An entity already keyed on its id is left as it is, so
keying anew again changes nothing more.

## Logging in

MitID offers no way for another application to approve a login, so Aula Connect runs MitID's
browser client and shows its QR code on a page of its own:

1. The config flow asks for the name and the MitID user ID, and starts the login in the
   background: an `AuthSession` per flow, holding the library's login client and how far it has
   come.
2. The flow's external step opens `/api/aula_connect/auth/<flow id>`. The frontend opens only an
   absolute http(s) address, and Home Assistant's own URLs may be ones the browser cannot reach,
   so the address is the one the browser used to start the flow.
3. The page asks `/status` once a second for the step, the QR code (two, shown in turn) and
   whether the login completed or failed; `/select_identity` passes the identity chosen when
   MitID offers several. The pages need no Home Assistant token, as they are opened in a new tab:
   the flow id in their address is known only to whoever started the flow.
4. When the login ends, the flow goes on by itself: to the entry with the tokens, or to a form
   that offers to try again. A completed login is kept a minute after the flow ends, so that its
   page sees it complete; one that did not complete is dropped at once.

Logging in again (reauth) and reconfiguring run the same login and update the entry in place. As
Home Assistant asks of both, an entry stays the account it is: the flow sets its unique id from the
user ID given and aborts (`wrong_account`) where it is another's, before any login. An entry from
before entries were kept by their account, still kept by its name, takes the account it logs in
with, unless another entry has it.

## Tokens

The library refreshes the access token when it expires, and hands the new tokens to a callback
that stores them in the entry. When Aula refuses the refresh token (`invalid_grant`), the
library raises `AulaCredentialError`; the coordinators turn it into `ConfigEntryAuthFailed`, and
Home Assistant asks the user to log in again. A calendar reading a period outside the two weeks
does so outside a refresh, so it starts logging in again itself.

The diagnostics read Aula once more through the library - the messages of the threads already
read on the newest page, never of one unread or sensitive, and the contact list of children of
every group of the children among the rest - which keeps the newest answer to each request in
memory and hands them out with every id, name, contact detail and link replaced by
another of the same length, keyed by a secret kept in Home Assistant's storage: the same value
gets the same replacement in every answer and every download, so that a download shows how
Aula's answers hang together and what they hold now, without saying who anyone is. Last, they
read again the three answers that mark what the guardian has seen - when the posts were last
seen, which threads are read, which notifications wait - and tell how many marks moved since
the first read, as `read_marks`: a mark that moves means that reading tells Aula it was seen.

The diagnostics also hold `read_failures`: each read Aula Connect makes for itself - a part of
the regular read, what is read only while subscribed to, a contact list, a child's coming and going -
whose latest attempt failed, with the redacted error and when it came, forgotten once that read
succeeds. Reading once more can succeed where those failed, as the diagnostics ask some methods
their own way; these say what the entities and the websocket API met.

Neither a token nor the MitID user ID is logged or in the diagnostics. Aula takes the access token
in the URL, and the HTTP client puts the URL in its errors, so every error text is redacted before
it is logged or shown, and the coordinators raise their own errors unchained from the client's.

## Reading Aula

Two coordinators read Aula, both first while the entry is set up, so that an Aula out of reach
retries the setup. Aula is asked as little as it can be: Aula's notifications say when to read
more, as Aula's own app has push notifications to say so and the integration none.

- **The data coordinator** refreshes every 5 minutes. It logs in - a check that the session still
  holds, which also tells a new API version and keeps Aula's session for the widgets alive - and
  reads the notifications. The threads and the vacation requests it reads once an hour, and at
  once when the notifications of them change: one comes, or one goes as it was seen in Aula. While
  a subscription listens to them (the threads' own, or a child's day for the vacation requests), they
  are read once a quarter of an hour old, at its start too (`async_subscribe`). At every read of
  the threads, where the unread threads do not match the notifications of messages, it counts it
  for the diagnostics (`threads_not_as_notified`): Aula notifies each message, a thread may be
  muted, and a thread may be read between two reads, so a difference is no fault in itself. The daily
  overviews (presence) it reads when they are worth reading (`schedule.py`): every 5 minutes
  while a child is expected to arrive or leave, by the day's plan (its `entry` and `leaves_by`:
  never a time Aula marks as its default (`isDefaultEntryTime`, `isDefaultExitTime`), which is no
  plan, such as 05:00 to 23:59 on a day with none), every 15 while it is there,
  hourly while it is sick, hourly while it is still checked in and the institution is closed -
  after closing, at night, at weekends and on closed days, with no limit at midnight, as Aula
  checks children out by itself late at night or early in the morning - and not at all once it
  has gone home, until its institution opens again. A round starts at each midnight in
  Copenhagen, but it does not read the overviews: Aula still answers with the day before, which a
  read at midnight would date to the new day. A date's first read is at its institution's opening.
  Once a day, and at set-up, it reads the institutions' hours and closed days for the next two
  weeks, the children's registered vacations, and their plans of today and tomorrow; a read of
  the hours that fails is tried again an hour later, the last good values kept meanwhile. A
  weekday Aula tells no hours for is 6 to 18, a weekend day closed. The children's presence
  configurations it reads hourly, all in one request, where someone may report sick: each child's
  sick-report route is worked out from them and the login's widgets, by the library's
  `sick_route_of`.

  Aula's daily overview (`presence.getDailyOverview`) names no day: how it is dated is under
  [A child's day](#a-childs-day). When presence is next read is worked out from the child's
  presence today and its plan, so that a child still checked in is read hourly until Aula checks
  it out, on a closed day too.

  `homeassistant.update_entity` reads everything at once (`async_request_refresh` is forced).
  Apart from its rounds, it reads parts alone (`async_read`), without the login check and
  sharing a lock with the rounds so that neither overwrites what the other read: after a change
  made in Aula, in the background, only what the change touched - the presence after a sick
  report or taking it back, the notifications after a post or an album seen, the threads after a
  thread read, both after a reply, the vacation requests and the notifications after an answer
  to a request - so that the answer to the user does not wait; and the notifications first, where
  they are over a minute old, when a post or an album appears. Notifications read this way that
  came or went read the threads or the vacation requests too. `aula_connect/refresh` of the threads
  or the notifications asks for a round (`async_request_read`), which Home Assistant's debouncer runs at
  once and at most once more after 10 seconds.
- **The calendar coordinator**, every 10 minutes: birthdays, events, weekly plans, EasyIQ plans
  and newsletters, two weeks ahead. It does not log in: the data coordinator, which refreshes
  first, does so for both. Each calendar registers what it needs - an institution or a child - and
  each kind is read again only when it is older than its interval: a day for birthdays, two hours
  for the rest. A calendar is redrawn only when its own data was read. Periods outside the two
  weeks are read from Aula when the calendar asks for them.
- **The coordinators of what is subscribed to** (`subscribed_coordinators.py`): Home Assistant
  `DataUpdateCoordinator`s for the news, the albums and the groups of the contact lists. No
  entity listens to them, only the websocket subscriptions, so they read only while one does.
  Home Assistant schedules a coordinator's first read one interval after its first listener
  (`helpers/update_coordinator.py`, `async_add_listener`), so subscribing to one reads it
  (`async_subscribe`) where nothing is read or what is read is older than its interval, whoever
  else is subscribed to it, and while it is subscribed to the next read is due an interval after
  the last, not after the listener came. Where that read fails, what was read before is kept and
  sent; only where nothing has been read is the subscription refused. The news has no interval:
  it is read when it is first subscribed to, and again only when a notification of a post comes
  while it is subscribed to, or on `aula_connect/refresh` - never at an interval, as reading the feed moves Aula's mark of when the posts
  were last seen (`aula-behaviour.md` in the library). The albums are read every 45 minutes while
  subscribed to, as Aula's links to their pictures expire within the hour, and when a notification
  of a picture comes while they are subscribed to, a new picture in an album already known too; one that comes
  while a read is under way reads again after it, unless what was read holds its post or album.
  The contact groups are read weekly, and each group's contact list is kept in memory and
  forgotten a week after it was read, on `aula_connect/refresh` and at an unload: never on disk. A
  refresh is the coordinator's `async_request_refresh`. Where a post or an album appears that the list before did not have, and
  the notifications are over a minute old, the notifications are read first.
- **What is unread** (`notifications.py`) is what Aula's notifications say, and nothing else:
  there is no "new", no timer and nothing that "appeared". The notifications of one item - a
  badge and an alert, twins sharing the first two `:`-parts of their ids, as Aula's portal pairs
  them - are one item, and it is unread while it has a badge: every unread indicator of Aula's
  web app counts badges alone, alerts feed only its bell list, and Aula clears by badge, so an
  alert can outlive its badge. One function per kind of Aula's notifications makes them into the ids of
  what is unread, read from the library's model of each event type, never a field by its name:
  the posts, the pictures and videos with their albums (Aula's Gallery and Album areas are one
  kind, so that no picture counts twice), the vacation requests' answers, and the threads Aula
  notifies of. The pictures of one album are one item, as Aula's web app counts its gallery by
  album and shows how many pictures are new only on the album itself; a picture whose
  notifications name no album is one alone. The entities, the events, the websocket commands and
  the counts all use them. A thread is the one exception: it is unread by its own read mark, which Aula's "mark as unread"
  sets too; a notification of a message only has the threads read again.
- **The events** (`notification_events.py`) follow the data coordinator's reads of the
  notifications. Each read, the items not seen at the read before fire once, on the event entity
  of their kind, by Aula's own event type in snake case; the new pictures and videos of one album
  of one event type at a read fire as one. The notifications seen are kept in a private store of
  the entry, so that what came while Home Assistant was down fires at the next start; at the very
  first setup there is nothing to compare with, and nothing fires. The store is followed only once
  Home Assistant has started (`async_at_started`), as automations arm their triggers only then,
  and a read that failed, or one for no children, tells nothing. Aula is asked for the
  notifications of the children whose device is enabled, so each one seen is kept with the
  children it was asked for, and forgotten only once a read that asked all of them no longer has
  it: a child's device disabled and enabled again fires nothing again. A notification of an event
  type the library does not know fires as `unknown`; one of an area it does not know fires nothing.

A part of Aula that cannot be read - the login, the daily overviews, the threads, the
notifications, or one kind of calendar - is read once more after 10 seconds, and a daily overview
missing for a child too. Only when the second read fails as well do the entities that show that
part become unavailable; the data from before stays in place for when it can be read again. The
log says so once, and once more when Aula can be read in full again. A round that fails as a
whole, as when the four minutes it may take have passed, is thrown away whole: what it
read counts as not read, and what it was asked to read is asked of the next round.

A value Aula sends where the library reads one of a known set - a presence status, a lesson's
status, a kind of event or of notification - and that the library does not know is its
`AulaUnknown`, never guessed. Every table that names such a value for the API is keyed by the
library's own enum, so a value not known is `unknown` wherever it is sent, and only Aula's own
`other` of a calendar event stays `other`. The library notes each such value as an anomaly, with
the field and the raw value alone; Aula Connect raises one repair issue for each field and value,
named by a hash of the two, for every login together and whatever the option to be told of what
is new says: a value not known is a fact shown as unknown to every user, and only a report of it
makes it known. The issue is persistent, so a restart keeps it while the anomaly, kept in memory,
is gone; at each setup an issue whose value the library now knows is deleted, and the last entry
removed deletes them all. A date's record keeps Aula's status as sent, so a status learnt later
is read anew from it.

Which calendars an institution has follows the widgets Aula lists for it: weekly plans and
birthdays with the weekly plan widget, EasyIQ with EasyIQ's, newsletters with MinUddannelse's.

## Devices

Aula has a child once for each institution it is at, with an institution profile of its own
(`AulaChildProfile.id`). The login is a device, named as the entry, and each child at each
institution a child device of it: identified by the login's identifier and the child's id, named
by the child's first name and the institution's name, as two institutions can both take sick
reports. The entities of a child at an institution are on its device; the login's own - what is
unread, the events of the notifications, the parents' calendars - on the login's. A unique id never names a
device, so moving an entity onto its device keeps its unique id, and the entity registry keeps its
entity id.

A child whose device the user disabled is left out where the data coordinator reads the login:
its profile is taken out of the profiles before anything else is read, so neither coordinator,
no calendar, no picture, the websocket API nor the actions ask Aula anything for it. Disabling a device
disables its entities, which leave Home Assistant by themselves; the entry reads Aula again at
once, without the child. Enabling it enables them again, and Home Assistant reloads the entry 30
seconds later, as it does for every entity enabled again.

After each read of the login, a child device whose child Aula no longer lists is removed with its
entities, unless it is disabled: the user left that one out, and may delete it once Aula no longer
lists the child. A child Aula lists anew gets its device and entities at the read that finds it.

## Entities

- Three sensors per child (status, presence, minutes present), and per child the school day
  today and tomorrow and its start and end, each a fact of the child's day of today in
  Copenhagen, made by the same functions as `aula_connect/day/subscribe`'s (see
  [A child's day](#a-childs-day)). The presence entities are unavailable only while the overviews
  cannot be read; where their fact is not known, they are Home Assistant's unknown.
- Five binary sensors per entry, for what is unread, from the message threads and notifications.
- An event entity per entry for each kind of Aula's notifications - calendar, schedule, presence
  (Aula's coming and going), messages, posts, pictures (Gallery and Album), documents, administration and file
  scanning - each with every event type Aula's web app knows, as which kind sends which type is
  not known, and `unknown` for a type Aula adds that is not known yet. Its data is uniform: the
  entry's id, the device of the child Aula names (`device_id`, None where the login has no such
  child), and Aula's ids of what the item is about (`child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`,
  `common_file_id`, `document_id`), each None where none is named; of a message only the thread's
  `subject`, never its text, as Home Assistant keeps an event's data in its database; of a post
  only its `title`. An entity exists only where `unread` is shared, and the messages', posts' and
  pictures' only where reading them is shared too.
- An events calendar per child and per parent for each institution, and the other calendars per
  child.

Names come from the translations. A child's entities are named for what they show, as their
device names the child and the institution; a parent's calendar has the parent's first name and
the institution's name as placeholders. A few calendar details are Aula's rather than Home
Assistant's:

- A parents' meeting runs over days while parents book a time; once booked, it shows only the
  booked time, and until then is marked `<!>`.
- A meeting without the child is not in the child's calendar.
- A birthday is shown in every year of the period asked for, on 28 February outside a leap year
  for one born on 29 February.

## Websocket API

The API's final shape - every websocket command's request, answer, events and errors, the actions,
and the entities with their attributes and event data - is stated as a JSON Schema in
`api/aula_connect.api.json`, and in words in [the websocket API reference](websocket-api.md),
which `python scripts/api_doc.py` generates from it.

A client reads each child's weeks, the news feed and the institutions' hours through these
websocket commands. Those that read mark nothing read and write nothing to Aula; those that
change Aula say so below. Any user may call them, as a client's users need not be
administrators, each with the right it takes; they send no token, no MitID user ID and no
UNI-login.

Every error is sent translated (`websocket_api._send_error`), with Home Assistant's codes where
they fit: `not_found`; `invalid_format` for a request its schema or a check of the same kind
refuses, a period too long among them (`invalid_period`); `not_allowed`, imported from Home
Assistant, with the key `right_missing` and the right as the placeholder `right`; `not_supported`;
`service_validation_error`, sent explicitly, where the library or Aula Connect refuses a change by
Aula's rules before sending it (`invalid_request` with the library's reason, or a key of its own
such as `no_custody` or `event_not_answerable`), as an action raises `ServiceValidationError`;
and `home_assistant_error` where Aula cannot be reached or read. A change has codes of its own:
`not_sent`, `not_done`, `outcome_unknown`, `unsettled`, `slot_taken`, and for a call's request
`in_progress` and `request_conflict`. An id of Aula's is a JSON integer of at least 1 and never a
boolean (`websocket_api.AULA_ID`), as Python takes `True` for 1; the limits of a comment, a name
who fetches and a reply are the library's own constants.

A list is sent by a subscription, Home Assistant's own pattern (as
`todo/item/subscribe`): it answers, sends the data at once, and then only when it differs from
what it sent last, shaped by the rights of the user subscribing, which are checked anew at each
subscription. When the entry is unloaded - reloaded, as when whose it is or its rights change, or removed - it
sends `{"ended": true}` once and nothing after; none outlives a reload, so none keeps the rights
it began with, and a client subscribes again when Home Assistant's `config_entries/subscribe`
tells that the entry is loaded. There are no one-shot commands for the lists, and no command is
kept beside the one that replaced it.

- `aula_connect/info` answers what a client needs to know of the API before it uses it: `api`,
  the contract's major version, `revision`, the additions since, `version`, the integration's,
  `change_groups`, the groups each command's change belongs to, two changes clashing where their
  groups meet, by the command without `aula_connect/` as a listed change names it, `limits`, every
  limit the API holds a request or an answer to (`websocket_api.LIMITS`), among them `day_days`,
  the most days a day subscription takes, and `plan_ahead_years`, how far ahead a plan may be
  saved, `notification_kinds`, for each kind of what is unread whether Aula clears its
  notifications (`clearable`) and the kinds a clear of it clears with it (`clears`), and `deprecated`,
  what a later version drops and is still kept, each with its `kind` - `command`, `field`,
  `action`, `entity` or `attribute` - its `name` and the revision it was deprecated `since`.
- `aula_connect/child/subscribe` answers, then sends `children`, the children of every loaded
  entry but those whose device is disabled, each with its entry's id and the id its calendars are
  kept under (`child_id`), its names and its institution's name, and again each time an entry's
  data is read or its state or options change, a device, an entity or a person changes, where
  that changes what the user is sent.
- `aula_connect/week/subscribe` takes an entry, a child and a period of 1 to 21 days (`start`
  included, `end` not), answers, and then sends the period's lessons, other events, Meebook
  tasks and birthdays, each sorted by time and null where Aula could not be read for a part of
  the period, rather than a part left out - lessons and events by Aula's id, a lesson's `status`
  `normal`, `substitute`, `cancelled`, `absent`, `to_be_deleted`, `will_be_updated` or `unknown`
  for one the API does not name, with `held`, false only for a cancelled lesson, as Aula's web app
  draws only that one as deleted, and null for an unknown status, `support`, whether it is a
  second teacher in another lesson ("2 lærere"), and `subject_key`, the key its subject is matched
  by (see [The things to bring](#the-things-to-bring)), a task's `subject_key` too, null where it
  names no subject, an event's and a task's kind `unknown` where Aula adds one the
  API does not name, an event's kind `other` where it is Aula's own `other` - `weeks`, each week
  the period touches by its Monday (`start`), with `plan`,
  `published` where its weekly plan holds a task or a note for the child, `empty` where it holds
  none, `none` where the institution has no weekly plans, and null where they could not be read,
  the tasks read for the whole of each week, and the days asked keeping their tasks where only the
  rest of their weeks could not be read but the calendar coordinator holds the days - an event that repeats once for each occurrence in
  the period, with the event's id and `occurrence`, the local day it starts, which is null for
  one that does not repeat, as Aula's portal tells a repeating event by its `repeating` and reads
  and answers an occurrence by its start's day - and what the child brings (see
  [The things to bring](#the-things-to-bring)): `pack`, null where the lessons could not be read,
  as what is brought for a lesson is not known then, or else every day of the period by its ISO day,
  each item with its `name`, its `key` (`packing.thing_key`) and `icon` (null where it has none), the `subject` of the
  lesson it is brought for and its `subject_key` (both null for the day itself), its `contents` for the child (`name`,
  `icon`), whether a change touched it (`changed`) and the ids of the changes that did
  (`change_ids`), a thing removed left out; and `changes`,
  those for the child that can apply on a day of the period, each with `id`, `child_ids`,
  `start`, `end`, the day after its last, null until further notice, `until`, the first day it no
  longer applies to the child - by its own end or where a later change of the same part takes
  over - null while it applies until further notice, and the keys of the things it names
  (`thing_key`, `replaces_key`); and `things`, the standard's
  things in their order, each with its `name`, `key` and `icon` (null without one) and
  `icon_settable` false, as a thing of the standard keeps the icon set for it, for a change to
  choose from; and `used`, the things typed in the child's changes that are not the standard's,
  each `name` once with its `key`, its `icon`, `icon_settable` true, and the local day the newest change naming it was made (`last_used`),
  newest first, to choose from again. Each task has `done`, whether it is important and ticked done, and each thing to
  bring `packed`, whether it is ticked packed that day (see [Ticks](#ticks)). It sends them again
  when the standard, a change or a tick changes, from the days as last read, without reading Aula. A malformed
  period is refused as `invalid_format`, an entry or child not loaded as `not_found`.
- `aula_connect/pack/change/create` takes an entry, `child_ids`, `start`, `end` (the first day it
  no longer applies; null or left out for until further notice), `changes` (1 to 50, each with
  `kind` - `replace`, `add` or `remove` - `where` - `kind` `thing`, `subject` or `day`, and the
  thing's or the subject's `name` - `thing`, `replaces` and `icon`, an `mdi:` icon for the thing
  brought, null or left out for none) and `request_key`, and, with `pack_changes`, keeps every
  change for the same children and days, with the connection's user as its `author`, answering
  with them in order (`changes`). An `icon` is the thing's, wherever it is brought; null leaves
  the thing's as it is. They are kept all or none: one that cannot be kept refuses the command,
  and nothing is kept, saved or sent; those kept are sent once, so that a user's save is one
  decision.
  `aula_connect/pack/standard/update` takes an entry, `child_ids`, `changes` as above and
  `request_key` and, with the same right, applies each change to the standard for each child in
  turn, all or none, answering `{}` (see [The things to bring](#the-things-to-bring)); the changes
  kept are left as they are.
  `aula_connect/pack/preview` takes an entry, `child_ids`, a `date`, `changes` (0 to 50, as
  above) and `standard` (false unless given) and, with `pack_changes`, answers `children`, for each
  child its `child_id`, `pack`, what it would bring that day were the changes kept for it - for that
  day, made after every change kept, or, with `standard`, applied to the standard - as the week
  sends a day, and `idle`, the indexes of the changes that would change nothing of it. It keeps,
  saves and sends nothing, and reads Aula no more than the week does: a client can tell what a
  change makes of the day, a thing added with what it holds, before anything is kept. Where the
  day's lessons cannot be read, it is `home_assistant_error` (`cannot_connect`).
  `aula_connect/pack/thing/update` takes an entry, a `thing` and an `icon` (null for none) and,
  with the same right, sets the thing's icon wherever it is brought, answering with the `thing`
  (`name`, `icon`); a thing no rule names is `not_found` (`thing_not_found`).
  `aula_connect/pack/change/delete` takes an entry and a `change_id` and, with the same right,
  forgets it, answering `{}`; a change not kept is deleted already, saving and sending nothing.
  They touch only the entry's store, never Aula.
  A client cannot tell whether a command lost on the connection was kept, so creating changes and
  changing the standard take the key of the user's call, as a change sent to Aula does: the key,
  the user and the digest of what the command was sent with are kept with what it answered, in the
  same write of the entry's store as the change, for as long as a change sent to Aula keeps its
  outcome. The same key sent again with the same command and arguments answers as it did,
  keeping, saving and sending nothing; with another command or other arguments, or a key a change
  sent to Aula was sent with, it is `request_conflict`, and a key whose change to Aula is being
  made ready `in_progress`. `aula_connect/request/get` tells such a call `done` with what it
  answered. Any other call is kept, the same as one kept or not, so a change made again after a
  later one decides once more. No answer and no subscription sends the key. Setting an icon again
  and deleting a change again change nothing, so they take no key. The action `add_pack_change`
  takes none either, as each call of it is a decision of its own. A change that ends before it
  starts, names a thing or a subject where it should not or not where it should, or a thing to
  bring or take away where its kind wants none or one, an icon on a removal or not of the form
  `mdi:name`, no change or more than 50, or a `request_key` empty or too long, is
  `invalid_format`; a child not the entry's is `not_found`.
- `aula_connect/task/tick` takes an entry, a child, a `task_id`, its `date` and `done`, and
  `aula_connect/pack/tick` an entry, a child, a `date`, a `thing` and `done`: each ticks it, or
  takes the tick back, answering `{}` (see [Ticks](#ticks)). Ticking done what the weekly plan
  does not mark important that day, or packed a thing the child does not bring that day, is
  `not_found`, as is an entry or a child not loaded; a tick is taken back whatever the day holds.
  Where Aula cannot be read for the day, ticking done or packed is `home_assistant_error`
  (`cannot_connect`), not `not_found`, as nothing tells the task or the thing is gone.
- `aula_connect/plan/subscribe` takes an entry, a child and a period of 1 to 21 days (`start`
  included, `end` not), reads what of the child's coming and going is not read or a quarter of an
  hour old (see [Planned coming and going](#planned-coming-and-going)), answers, and sends
  `start`, `end`, `days`, every day of the period, each with its `date`; its `plan`, the shared
  `plan` a child's day tells as `planned` too, from the same function (null where the child does
  not attend the institution that day, the plans were not read, or Aula registers no presence of
  the child and holds no plan of it that day): `id`, null where Aula tells none, `entry` and
  `exit`, null for Aula's default and `exit` for a child that decides itself, `leaves_by`, the
  exit or the end of a self-decider's interval, `exit_type` - `picked_up_by`, `self_decider`,
  `send_home`, `go_home_with`, or `unknown` for one Aula Connect cannot read, the day then locked
  `unsupported` so that no client saves over it - `exit_with`, the person a way home names (its
  `text` as Aula has it, `name`, `relation`, `group`, `kind`, `pickup_id` and `key`), or null,
  `self_decider` (`start`, `end`) and `spare_time` (`start`, `end`, `comment`), each null where
  it has none, `comment`, `outside_opening_hours`, Aula's own flag, and `series`, null where the
  plan does not repeat (`repeat`, `unknown` for one Aula Connect cannot read, the day then locked
  `unsupported` too, `start`, `end`, the day after the series' last or null for no end, and
  `parity` for every second week); `locked`, why it cannot be planned (`weekend` for
  every Saturday and Sunday, past ones too, `past`, `too_far`, `closed`, `vacation`,
  `no_custody`, `unsupported`, or null); `bounds`, the institution's general or specific hours of
  the day, both included, that a plan's times are held to, null otherwise; and `listed`, the ids
  of the listed changes of the child's times shown to the user that cover the day, a series on
  each date it repeats on; `types`, the ways home the child is offered in Aula's order; `fields`,
  whether the guardian may set `entry`, `exit` and `spare_time`; `custody`, false only where Aula
  says the guardian has neither custody nor extended access; `pickup`, `parents` (`name`,
  `relation`, null where Aula tells none, and `key`) and `others` (`id`, `name` and `key`, the
  name's identity); and `often`, the child's `entry` and `exit` times ("HH:MM") and the
  names it was `picked_up_by` in the 60 days remembered, each `value` with its `count` and the
  day it was `last_used`, the most used first, then the last used first. It sends again when what is kept of the child is read anew and differs,
  when the entry's data is read, for the custody, and when the changes listed change a day's
  `listed`, the days as sent last with it alone changed; it takes no right, as the child's day is
  none. Before it answers it sends nothing, and an entry unloaded meanwhile is `not_found`; a
  read that fails at the start is `home_assistant_error`.
- `aula_connect/plan/save` takes an entry, a child, `date`, `exit_type`, `entry`, `exit`,
  `exit_with`, `self_decider_start`, `self_decider_end`, `comment`, `spare_time` (`start`, `end`,
  `comment`), `repeat` (`never` without one), `repeat_end`, the day after the series' last, and
  `scope` (`day` or `series`, required where the date's plan is a day of a series), and,
  with `presence_plans`, saves the plan (`presence.updatePresenceTemplate`), refused as
  `service_validation_error` with `plan_day_` and the day's `locked` where it cannot be planned,
  `plan_day_unsupported` where the plan it holds has a way home or a repeat the API does not name.
  `aula_connect/plan/overlap/get` takes the child, `date`, `repeat` and `repeat_end` and answers
  `overlap`, the period (`start`, `end`, the day after its last, null for no end) Aula says a
  repeat would overwrite, or null - asking Aula nothing for `never`.
  `aula_connect/plan/repeat/delete` takes the child, `plan_id` and `date` and ends the repeat the
  day before (`presence.deleteRepeatingPresenceTemplate`).
  `aula_connect/pickup/create` takes an entry, `child_ids` and `name` and saves the name,
  stripped (`presence.savePickupNames`), or sends nothing where each child has it already;
  `aula_connect/pickup/delete` takes an entry
  and `pickup_id`, one of `others`, and deletes it (`presence.deletePickupResponsible`), the
  child it is for found in what is kept or else read; `aula_connect/go_home_with/list`
  takes the child and answers `children`, each `name` and `group`
  (`presence.getGoHomeWithList`), read when asked and kept nowhere, as it names other children.
  All take `presence_plans`; each change is sent once, refused as `service_validation_error`
  (`no_custody`) where Aula says
  the guardian has no custody of a child it is for, and reads the plans subscribed to again after,
  without waiting.
- `aula_connect/event/get` takes an entry, an event's id and, where the client knows it, a child (null
  for none), reads
  what Aula tells of the event alone (`calendar.getEventById`), and answers `event`, it as it concerns
  the guardian, the entry's children it invites and the child asked for: `children`, those of the
  entry's children Aula lists among the event's invitees, matched by their institution profile
  ids, each `child_id` with the time booked for it and `needs_booking`, whether the guardian may
  still book a time for the child and none is booked - a meeting, not deleted, its deadline not
  passed, to which the guardian is invited, not as a child - and empty where Aula lists none, as a notification of an
  event names no child and none is guessed; `booked`, the time booked for the child asked for; the description as Aula has it, HTML included; the place; who created it, with their
  role, null where Aula's role is a guardian's or a child's, as Aula's web app names no one then, and who organises it too; the groups invited; how many were invited and how many
  answered (`invited_count`, `answered_count`), never who; the guardian's own answer, `unknown` for
  one the API does not name, and when it was given; the `deadline` and whether it passed; the time
  booked for the child and where; how many attachments (`attachment_count`); and whether it is
  private or deleted. It tells too whether the guardian may answer it: `can_answer`, where the
  guardian is invited to an event that is no meeting, it is not deleted and its deadline has not
  passed, with `answer_options` (the library's `EVENT_ANSWERS`, `accepted` and `declined`, as
  Aula's portal never lets a guardian answer `tentative`); `answered`, whether the guardian's
  answer is `accepted` or `declined`; `awaits_answer`, where it may be answered and is not yet;
  `overdue`, where Aula says its deadline is exceeded while the guardian is still asked - an
  invitation not answered, or a meeting the guardian books in with a child invited that has no
  time booked - and it is not deleted; `participants`, where it asks how many
  come, the most that may (`max`, null for no limit), how many have said they come (`taken`), the
  most the guardian may answer that come (`max_answer`: the room left, their own earlier
  acceptance counted back, never below none nor above the most), and the guardian's own numbers (`adult_count`, `child_count`); `series`, for a repeating event, the
  day of the occurrence read as the library answers it (its start's day) and whether the series
  may be answered at once; and `meeting`, for an event with time slots, the room for each time,
  each time of each slot with its place, room left (`free`, how many more can book it), whether it is blocked, whether it is the
  child's own, and whether the guardian may book it for the child now (`bookable`: `can_book`,
  room left, not blocked and not the child's own; false where no child is asked), and `can_book`, where the child asked for and the guardian are invited, the
  guardian not as a child, and the meeting is open. With `occurrence`, a day, it reads that
  occurrence of a repeating event. An entry, child or event not found is `not_found`; an event
  Aula cannot be read for is `home_assistant_error`, with no token in its message. It is read
  when it is asked for, not polled.
- `aula_connect/event/answer` takes an entry, an event's id, `answer`, `occurrence` (a day, or
  none for the whole event), `adult_count` and `child_count` (0 to 20, or none) and answers the
  guardian's invitation (`calendar.respondToSimpleEvent`). `aula_connect/meeting/book`
  and `aula_connect/meeting/move` take an entry, a child, an event's id, `slot_id` and `index` and
  book the child's time (`calendar.respondToTimeSlotEvent`) or move it
  (`calendar.updateResponseToTimeSlotEvent`);
  `aula_connect/meeting/decline` takes the same, `slot_id` and `index` optional, and declines the
  meeting for the child and every guardian of it
  (`calendar.removeBlockingOrResponseToTimeSlot`): where a time is named,
  the meeting is read first and the time must be the one booked for the child, or it is
  `service_validation_error` (`meeting_time_not_booked`) and nothing is sent. All take
  `event_answers`. An answer reads the event first, `not_found` where Aula tells nothing of it,
  and refuses the scope and the numbers as `check_event_answer` does. The library reads the event
  before each and refuses, before sending, what else Aula's portal would not send
  (`service_validation_error`, `event_not_answerable` for an answer and `invalid_request`
  otherwise);
  a time taken, as read or as Aula answers 409, is `slot_taken`. Each is sent once; after it, the
  event kept for the unread items is forgotten, and the calendar's events (`async_read_events_soon`,
  which makes them due) and the notifications are read again in the background. No notification
  of Aula is deleted for it.
- `aula_connect/post/subscribe` takes an entry and, with `news_read`, sends the newest 20 posts
  of its news feed: each one's title, text as Aula's HTML, when it was written, whether it is
  important and from when (`important_start`) to the day after the last (`important_end`), its
  author and institution, the groups it is shared with, how many comments it has
  (`comment_count`), what is attached (below), the `child_ids` Aula relates it
  to among the login's children, every one of them where Aula names none, and whether it is `unread`: whether Aula has a badge of it. Reading the feed moves when
  Aula says the posts were last seen, which Aula shows nowhere, and leaves the notifications as
  they are; it is read as the coordinator of the news says, never at an interval.
- `aula_connect/post/mark_seen` takes an entry and a post's id and, with `news_seen`, deletes Aula's notifications of the post, read anew first, as Aula's portal does when a
  post is shown: it is no longer unread, in Aula as in Home Assistant. It answers
  `notifications_deleted`, how many went, and sends nothing where there are none. The notifications are read again after, in the background.
- `aula_connect/album/subscribe` takes an entry and, with `gallery_read`, sends the newest 20
  albums of its gallery: each one's title, description, when and by whom it was made, small
  pictures of it, and `unseen_count`, how many of its pictures and videos
  Aula has a badge of. `aula_connect/album/get` takes an entry, an album's id and a `page`, 0 the
  first, and answers with the album, `media_count`, how many pictures and videos it has in all,
  the page's 12 of them, the newest first, as Aula's web app reads an album, since Aula takes
  seconds to answer for more, and `more`, whether a page follows: each a picture or a `video`, a
  picture of it at two sizes, its file, the entry's `child_ids` tagged in it and every child
  `tagged` by name, whether it is `unseen`, and `by` whom it was put there. It is read when it is
  asked for.
- Every picture in those two answers - the albums' covers, and a picture's or a video's small and
  large picture and a picture's file - is at an address of Home Assistant's own,
  `/api/aula_connect/picture/<entry>/<key>`, signed for the refresh token of the connection it is
  sent to (`async_sign_path`) for 8 days, the same address given again until a day of it is
  left. The key is a hash of the entry and Aula's link without the query that signs it, so that
  it stays the same while Aula keeps the picture, though Aula's link changes each time it is
  read. The view takes the signature or a token like any of Home Assistant's, checks
  `gallery_read` for the user, and answers with the picture read from Aula there and then, with
  `Cache-Control: private, max-age=604800, immutable`: the browser keeps it a week, and Home
  Assistant keeps nothing of it but Aula's link, in memory, forgotten a day after it was last
  given. A link 40 minutes old or refused is read again first - a picture alone
  (`get_media`), the covers with the albums - once for every address asking meanwhile; a picture
  Aula has no more is `404`, and Aula unread or answering with no picture `502`. A video's `url`
  is Aula's own link; its `file` is an address of a file (below). Home Assistant's signing key is made
  anew at each start, so the addresses change then. The actions answer with the same addresses,
  signed for the user calling - the refresh token of the connection or the HTTP request they call
  through, else the one they used last, long-lived ones included - and for an automation, or a user with none, for Home Assistant's content
  user, who has the rights shared with every user; a video's `url` is null there, as Home
  Assistant saves an action's response in a trace on disk, and Aula's links are never in one.
- What is attached to a post or a message has, beside Aula's own links (`url`, `thumbnail`), a
  `file` and a `preview` at an address of Home Assistant's own,
  `/api/aula_connect/file/<entry>/<key>`, named, signed and forgotten as the pictures' are, and a
  gallery video's `file` is one too. `file` is null for what Aula does not keep itself: a link
  elsewhere, a document, which opens in Aula alone, and a file not available. The view checks the
  right to what the file belongs to (`news_read`, `messages_read`, `gallery_read`) and passes the
  file on from Aula as it comes, 64 KB at a time, with the browser's `Range`, as a phone plays a
  video only from ranges; nothing of it is kept, in memory or on disk. A link 40 minutes old or
  refused is read again first, once for every address asking meanwhile: the news feed, which is
  otherwise read again only when Aula notifies of a post, the thread, or the video alone. A post
  no longer among the newest is `404`, as no post is read alone by itself. An answer Aula stops
  part-way closes the connection, so that it is not kept as a whole file.
  - `format` is what a client can show it as: `picture`, `video` or `sound` as Aula tells the
    medium is, else by the ending of the file's name or link, `pdf` too; `file` for any other, and
    `unknown` for a medium Aula adds.
  - The address is Home Assistant's own, where a page or an SVG drawing would run its scripts with
    the user's login. So a file is told only as one of a list of picture, video, sound and PDF
    types; any other is `application/octet-stream` with `Content-Disposition: attachment`, and
    every one has `nosniff`.
  - The pictures of the people Aula names are files of this kind too, since revision 5: `picture`
    of each child and guardian of a contact list and of who a message is `from`, `author_picture`
    of a post and `creator_picture` of an album, null where Aula has none. Aula has one picture of a teacher
    wherever it names them, so the key of a person's picture is of the right it takes as well: who
    may read the news alone opens the picture the news gave, not the one a message gave. A
    link grown old is read again with the news, the thread, the albums, the album, or the contact
    list, which is then kept a week from there. A contact list's pictures are answered with
    `Cache-Control: no-store`, as other families' details are never on disk, and their links are
    forgotten with the list.
- The pictures are marked seen as Aula's portal marks them (`removeGalleryNotification`,
  `clearNewMediaIndicators`), each with `gallery_seen`, once, and the notifications are read
  again after, in the background, where any went. `aula_connect/media/mark_seen` takes an entry and
  a picture's id, which a client sends when it opens the picture, and deletes the badges that
  the picture is new or that the guardian is tagged in it, not their alerts.
  `aula_connect/album/mark_opened` takes an album's id, which a client sends when it opens the album,
  and deletes the album's own notifications, that it was shared or had pictures added. Both look
  among the notifications last read, and send nothing where none is found: opening a picture or
  an album asks Aula nothing more. They only delete notifications, sent by themselves as a
  client opens something, so they are sent once and neither listed, nor held back, nor read back
  (`family_actions.mark_media_seen`, `mark_album_opened`), and take no `request_key`; where Aula
  gives no good answer, they are `home_assistant_error` (`cannot_connect`). `aula_connect/album/mark_seen` (Aula's "mark as seen") deletes the
  badges of every unseen picture of the album, by the notifications read anew first; a
  notification that the guardian is tagged in a picture names no album, so where there is one,
  the album's pictures are read, 60 at a time, to know whether it is in it. Each answers
  `notifications_deleted`, how many notifications were deleted.
- `aula_connect/notification/list` takes an entry and a kind and, with `unread`, answers with
  that kind's unread items one by one, in Aula's order (`unread_items`), as `notifications`: each
  with its `key`, event type (`unknown` for one Aula adds), when it was last notified, Aula's ids of
  what it is about and its title, from the notification itself, and every other part null where
  it is not of that item; an item naming an event has the `event`, read alone from
  Aula (`calendar.getEventById`), of the occurrence the invitation's notification names where it
  names one (`occurrence_of`), and told as `aula_connect/event/get` tells its `event`, or None where it
  cannot be read, and the `occurrence`, that day or None. Each event is read once for each occurrence while an unread notification names
  it, and kept in memory (`unread_events` of the entry's runtime data, by the event's id and the
  occurrence's day, as two invitations of one series name two occurrences) until none does, so
  that asking again at
  each change of what is unread reads nothing again. The pictures of one album are one item, with
  every unseen picture's id and how many are unseen (`unseen_count`, at least 1, and 0 for every
  other kind); a picture whose notification names no album
  is one alone. Its title is the album's only where the albums coordinator already holds it and the
  user reads `gallery`: the album list is never read for it, and a client reads the album itself
  when it opens it. A vacation request has its `vacation_request` from those read, to the day
  after its last. Of the messages, the items are the threads unread by their own read mark, each
  with its `time` its newest message's, and the `thread`, its subject, who started it, the staff
  in it and its newest message's text only with `messages_read`, null and none without;
  `message_notification_count` tells apart how many notifications of messages are unread, which
  is what clearing the messages clears, and is null for every other kind. A post's title is told only
  with `news_read`. A post is never read alone (`posts.getById`), as that may tell Aula it was
  read: it is told by its notification's title, and opened through the news. Whether a kind's
  notifications can be cleared is `aula_connect/info`'s `notification_kinds`, and nowhere else.
- `aula_connect/notification/clear` takes an entry and a kind, or none or null for all, and, with
  `clear_notifications`, tells Aula once to clear the guardian's badges of the part of Aula the
  kind is in, as Aula's "clear notifications from" does (`notifications.deleteBadgeNotificationByModule`):
  the calendar, the coming and going, the messages, the documents, the posts with the file
  scanning (Aula's overview), or the pictures (Aula's gallery). Aula's portal counts its Gallery
  area alone under the gallery, but clearing it deletes the badges of new pictures, in its Album area, too, as the
  owner's test showed. Without a kind, only the parts with something
  unread among the notifications last read are sent, as Aula's portal offers only the parts a
  profile has and a part not known might make Aula refuse the whole call; where none has, nothing
  is sent. The schedule and the administration Aula clears with no part; asking for them is
  `not_supported`. It answers `cleared`, each kind it cleared unread items of among the
  notifications last read with their `count`, and the notifications are read again after, in the
  background. Clearing the messages clears their notifications but leaves each thread's own read
  mark, so a thread marked unread in Aula stays unread: the answer says how many threads stay
  unread so (`threads_unread`, null where the messages were not cleared).
- `aula_connect/child/thread/list` takes an entry and a child and, with `messages_reply`, answers
  with the threads about the child that can be written about it in, each as
  `aula_connect/thread/subscribe` sends it, its text null for a user without `messages_read`:
  those of the newest page, and the one remembered for it and those `thread_ids` names from
  further back - where they are about the child. Those not among the newest about it are looked
  for once for all of them, the list read a page at a time from the newest, as Aula's portal does
  when it is scrolled, ten pages at most, until all are found. `remembered` is null, or the
  `thread_id` remembered for the child and whether it is `stale`: gone, closed or from before the
  school year, to be asked again. A reply about the child is taken in such a thread too.
- `aula_connect/thread/subscribe` takes an entry and, with `messages_read`, sends
  the newest page of its threads as the data coordinator last read them, in Aula's order: each one's subject,
  the time of its newest message, that message's text as Aula's HTML, whether it is read, the
  entry's `child_ids` it is about, who started it (`started_by`), whether it can be replied in
  (`can_reply`), and the names of the staff in it (`participants`: those Aula gives the role
  of an employee, and where it gives no role, those of no guardian of a loaded entry) - and `more`, whether Aula's list has more further back, as its page said. A
  thread marked sensitive says so and holds no text; to a user who may not see what is unread,
  every thread is read. `aula_connect/thread/list` takes an entry and a `page`, 0 the newest, and,
  with the same right, answers with that page of the threads, read from Aula then -
  `messaging.getThreads` with its page, as Aula's portal reads on when its list is scrolled to
  the bottom - in the same shape, with the same read for a user who may not see what is unread,
  and `more`. It only reads, once, when asked: it is never polled or tried again, and nothing of
  it is kept. A page below 0 is `invalid_format`. `aula_connect/thread/get` takes an entry and a thread's id and
  answers with its newest page of messages: each one's kind (`message`, `message_edited`,
  `message_deleted`, `auto_reply`, `recipients_added`, `recipients_removed`, or `unknown` for one
  Aula adds), time, text, and who wrote it, by name
  and role, and whether it was the guardian, and what is attached to it - a file, a picture or a
  video, a link, or a document of Aula's own, `unknown` for one Aula adds - each with its name and, while Aula has it
  available, where it opens, a document only in Aula, and whether it is `unread`: after the
  newest message the read mark says was read, of a thread Aula has unread to a user who may see
  what is unread; and the `thread` itself, with the `child_ids` it is about, read to a user who may not
  see what is unread. An unread thread names in `last_read` the newest message its read mark says
  was read, from the list of threads as last read, so before its messages are; null where none
  was, or the thread is read. A thread
  marked sensitive is `not_supported`, as Aula asks for it to be read in Aula alone; one not among
  the newest is looked for further back in Aula's list of threads, ten pages at most, as a client may
  name one it was given an address of, and one not there is `not_found`. With a `page`, the page of
  `aula_connect/thread/list` it was listed on, it is looked for on that page first, then on the
  page before it and, where more follow, the page after it, as a new thread moves the others a
  place further back and one gone a place nearer; only then from the newest. So a thread read on
  further back than ten pages still opens, is marked and is replied in. A `page` below 0 is
  `invalid_format`, and null is none; `aula_connect/thread/mark_read`, `thread/mark_unread` and
  `thread/reply` take it too.
  Reading leaves a thread as Aula has it.
- `aula_connect/thread/reply` takes an entry, a thread's id and a text and, with
  `messages_reply`, sends it to everyone in the thread, once, as Aula's portal does. One not
  among the newest is looked for further back, as `aula_connect/thread/get` looks for it, and one
  closed or not there is `not_found`. Once the reply has gone, the thread is marked read to it -
  by the id Aula answers the reply with, so that no message is read for it - and Aula's
  notifications of its messages are deleted, as writing in a thread in Aula leaves nothing in it
  unread; it answers `read`, whether it was marked. A thread marked sensitive is replied in all
  the same, as a reply reads nothing of it, but it is neither marked nor are its notifications
  deleted, which would read it. Where marking fails, the reply is still told sent, so that it is
  never sent again. With a `child_id`, the reply about a child's illness, it is the same reply, in
  a thread about the child alone, as `aula_connect/child/thread/list` finds them, or, with a
  `page`, as it is found by that page, and remembers it as the child's; null or none is a reply in
  any thread. Whichever confirms
  it - Aula's answer, its check as it is sent, or a check made later - the reply is finished
  alike.
- Whose a login is, and what may be done through it. An entry's options name the `person` its
  login belongs to, the rights of that person's user, its owner (`owner_rights`), and the shared
  rights (`shared_rights`) of everyone else: the other users and an automation,
  which Home Assistant runs without a user. A script or an assistant acts with the rights of the
  user who starts it or speaks to it, as Home Assistant runs a script with its caller's context
  (`script/entity.py`, `helpers/script.py`) and calls an assistant's tools with the speaking
  user's (`helpers/llm.py`). A login that belongs to no one has the shared rights alone,
  for everyone; one whose person is gone, or is no user, has no owner. The children's days are no
  right: they are read for every child whose device is enabled, and every user may read them. The
  rights are `unread`, `news_read`, `news_seen`, `gallery_read`, `gallery_seen`,
  `messages_read`, `messages_mark_read`, `messages_reply`, `contacts`, `sick_reports`,
  `vacations`, `vacation_requests`, `presence_plans`, `event_answers`, `clear_notifications` and `pack_changes`. Until the
  options say otherwise, the owner has all of them, and everyone else - whether the login belongs
  to someone or not - `news_read`, `gallery_read`, `contacts` and `pack_changes`, which changes
  only what Home Assistant keeps. A right added after an entry's rights were chosen is added to
  both its sets (`NEW_RIGHTS`; the entry's minor version 6 added `pack_changes`), or, where it
changes Aula, to the owner's alone (`NEW_OWNER_RIGHTS`; minor version 7 added `presence_plans`
and minor version 8 `event_answers`, which the shared set has only where chosen). `news_seen`, `gallery_seen`, `messages_mark_read` and
  `clear_notifications` act only on what is shown as unread, so a set that has one without
  `unread` is refused (`needs_unread`).
  The setup asks whose the login is, the user setting it up offered, then the owner's rights
  where it is someone's, then the shared ones. Each websocket command and action takes the right
  it needs, and refuses without it as `not_allowed` with the key `right_missing`, naming the
  right; `read` and `probe_widgets`, which read Aula as it answers, take no right: they are
  an administrator's, refused to any other user (`Unauthorized`) as Home Assistant's own
  administrator actions are, and the migration to minor
  version 9 took the right `tools` they took before out of both sets. Without `unread`, nothing is unread to the user. `aula_connect/child/subscribe` sends, for the user subscribing, the children of every loaded
  entry, their own logins first, each with `own` and `rights`, the rights the user has through the
  login, by the names the options give them, in their order. An entry from a release before its rights shares `unread` besides the
  reading ones, so that it keeps the entities it had; the rights a test build chose are not taken
  over (the entry's minor version 5 clears them), and the owner chooses them again.

  Home Assistant has no per-user access to entities, so the entities follow the shared rights:
  the children's entities are always made, and the login's unread ones only where `unread` is
  shared, the events as above; an entity of what is no longer shared is removed when the entry is set up again. An
  entity tells a message's subject, text and recipients only where `messages_read` is shared,
  and a post's title only where `news_read` is. What neither set has is not read from Aula: the
  threads only for `unread` or `messages_read`, and the sick-report routes only for
  `sick_reports`.
- `aula_connect/contact_group/subscribe` takes an entry and, with `contacts`,
  sends `contact_groups`, the groups its children are in - each once, with the `child_ids` in it,
  and `default` for the one Aula's portal shows first. `aula_connect/contact_group/get` takes an
  entry and a `contact_group_id` and answers with the `contact_group` (`id`, `name`) and every
  child of its contact list by name, as
  Aula's portal lists a contact list first, the household's own marked `own`, so that the whole
  class is there, each with its guardians, what each is to the child and what they let Aula
  show of how to reach them, and the picture Aula has of each; a group none of the children is in is `not_found`. They are
  other families' personal data: read when asked, kept in memory for a week, never on disk or
  logged, and in the diagnostics only pseudonymised, as every answer is.
- `aula_connect/unread/subscribe` takes an entry and, with `unread`, sends what Aula's
  notifications leave unread to its guardian, by kind - Aula's areas, Gallery and Album as one -
  each item by its `key`, what its badge and alert share of their ids, with its event type
  (`unknown` for one Aula adds) and Aula's ids of what it is about, as the events tell them, the
  pictures of one album one item with every unseen picture's id; of the messages, the threads
  unread by their own read mark, each keyed by its id, as the entity counts them; and `counts`, by
  kind, how many are unread: the posts once per `post_id`, an item without one not counted, as
  one post can have several items, the pictures by the unseen pictures, and every other kind per
  item.
- The subscriptions of the lists answer `not_found` for an entry not loaded, `not_allowed` without
  their right, and `home_assistant_error` where nothing was read of what they send and it could
  not be read at their start. A subscription is registered with its connection before its first
  read, so that a connection closed meanwhile stops it, and one stopped meanwhile lets go of what
  it followed at once. `aula_connect/refresh` takes an entry and a `kind` - `post`, `album`,
  `thread`, `contact_group` or `notification`, each with its right to read, `unread` for the
  notifications - and reads it again now, through the coordinator's
  `async_request_refresh` and Home Assistant's debouncer: at once, answering once read, but within
  ten seconds of a read it started it answers at once and reads at the end of those ten seconds.
  The subscriptions send what changed.
- `aula_connect/thread/mark_read` takes an entry and a thread's id and, with
  `messages_mark_read`, tells Aula the thread has been read to its newest message, as Aula's portal does when
  it is opened, once. A thread not among the newest is looked for further back, as
  `aula_connect/thread/get` looks for it; one marked sensitive is `not_supported`, and one not there
  `not_found`. It answers `changed`, whether there was a message to mark, and the threads are read again
  after, in the background.
- `aula_connect/thread/mark_unread` takes an entry and a thread's id and, with the same right, tells
  Aula once that the thread has not been read, as Aula's "mark as unread" does
  (`messaging.updateSubscriptionStatus` with the thread's subscription). It finds a thread as
  `aula_connect/thread/mark_read` does, answers `changed`, whether it was sent - not where Aula told no
  subscription to the thread - and the threads and the notifications are read again after, as
  Aula adds a notification of the thread.
- `aula_connect/unsettled/check` takes `unsettled_id`, a change listed unsettled, and reads it back where it
  is shown to the user asking (`not_found` otherwise), sending nothing; see
  [Unsettled changes](#unsettled-changes). It answers `result`, `done`, `not_done`, `sending`
  where the change is still out, which it does not read, or `unknown`, and `found`, the part
  found of each child the user is shown it for, each `child_id` with its `status`. The action `aula_connect.check_change` takes the
  same id, which the `outcome_unknown` error gives as its placeholder `unsettled_id`, and answers the
  same. Every change is one entry of one registry (`websocket_api.CHANGES`): its schema and how
  it is made ready; its right is declared with it (`unsettled.DECLARED`). Its websocket command,
  the read back of it and the action that sends it are all built from them.
- `aula_connect/unsettled/subscribe` takes nothing and sends `{"changes": [...]}`, the changes
  listed unsettled the user subscribing is shown (`listing.changes_for`), at once and each time
  what they are shown may have changed - the list, the device registry, an entry set up,
  unloaded or its options changed, a person changed - where it differs from what was sent last.
  An entry unloaded ends nothing: a change of a login not loaded is shown as it is kept. See
  [Unsettled changes](#unsettled-changes).
- `aula_connect/request/get` takes `request_key`, the key a user's call sent a change with, and `age`,
  the seconds since that call by the client's clock, and answers what became of it for the user asking
  alone, reading nothing (`family_actions.request_answer`), every field sent, null where the
  status has none: `preparing`, `not_sent` where nothing
  is kept of it, `forgotten` where nothing is kept of it and it is older than the 24 hours an
  outcome is kept, so that nothing can be told, `done` with its answer, `failed` with its
  error, or `unsettled` with the listed change it is or that held it back. Every change command
  requires `request_key`, 1 to 64 characters, and is `invalid_format` without it; the actions
  send none.
- `aula_connect/opening_hours/get` takes an entry, a child and a period of at most 62 days, `start`
  included and `end` not, and answers with the days the child's institution is closed, by name,
  each from `start` to the day before `end`, and its hours day by day, a day it is closed among
  them. A period that is empty, runs backward or is longer is `invalid_format`.

The days are chosen as the child's calendars choose them: lessons and events as the child's
events calendar (a meeting without the child left out, a booked meeting at its booked time),
tasks and birthdays only where the weekly plan widget is, and a birthday on 29 February on 28
February outside a leap year. What the calendar coordinator last read covers the days it was
read for; days outside them are read from Aula, as a calendar reads a period: where a part cannot
be read, that kind - the lessons, the events, the tasks or the birthdays - is sent as null, never
a part of it, so that a client cannot take what is missing for nothing planned; it is logged, and
a login Aula no longer accepts starts logging in again. The
days are sent again each time the coordinator reads the child's events, weekly plans or
birthdays anew - not at every poll, which mostly reads nothing - and only where they differ from
what was sent last, until the subscription ends. When the child's device is disabled, its
subscriptions send `{"ended": true}` once, as Home Assistant reloads an entry when a device is
enabled but not when one is disabled (`config_entries.py`, `EntityRegistryDisabledHandler`), and
the child is no longer read; while Aula no longer lists the child, nothing is sent of it. When the entry is unloaded (as it is to reload it
or remove it), the subscription sends `{"ended": true}` once and sends nothing more;
unsubscribing afterwards is still answered as a success. A child's days
(`aula_connect/day/subscribe`) follow the same rules, sending a day again only where it changed,
at Copenhagen's midnight too; while one is subscribed, the vacation requests are read once a
quarter of an hour old, the plans of its weeks as the plans' own subscription reads them, and the
weeks ahead that a run of its days off reaches (see [A child's day](#a-childs-day)).
A child's vacation requests are listed with each request's days read from Aula, and the
institution's hours as they are held, those of the days ahead not held read once for the span of
them all: a day gone by cannot be answered, whatever its hours.
A Meebook task's content is sent as Meebook has it, HTML included. Times are ISO 8601 with
their offset; an all-day event is sent as the local days it covers, its `end` the day after the
last. A lesson's `teachers` are full names, and its `status` one the API names, or `unknown`
for one Aula adds; a lesson Aula tells no status of is `normal`. Every value Aula or the library
tells that the API names by an enum is mapped by a table of its own (`enums.py`), so that a name
changed in the library changes nothing a client reads. A week's `plan` is `none` where the
institution has no weekly plan widget, without which there are no tasks or birthdays to send.

## Changes Aula answers with an error

Each change is sent to Aula once, and never again by itself: an error after it was sent does not
tell whether Aula did it, as Aula may fail after doing it, and a write sent again could do it
twice. The library tells the two kinds of error apart. A change that went out without a good
answer - the connection dropped after it was sent, no answer came in time, or Aula or Tabulex
answered with a server error - is `WriteUnconfirmedError`. Then where its result would show is
read at once (`family_actions.read_back`), and the change answers with what was found:

- Found done, the change answers as it does without an error, with `"after_error": true` added.
- Found not done, it is `not_done`: it may be sent again, on the user's call.
- Where that cannot be read - Aula does not answer, or Tabulex cannot be read for the child's
  absence, or what the change touched is gone - it is `outcome_unknown`. Nothing is guessed:
  `aula_connect/unsettled/check` and the action `aula_connect.check_change`, which only read, ask again
  by the change's id, which the error gives as its placeholder `unsettled_id`.

A change refused before or as it was sent - one that never reached Aula (the connection could
not be made, or timed out while it was being made), or that Aula refused with a client error
(4xx) - was not done, and nothing is read back: it is `not_sent`, in an action and in the
websocket API alike. Only a change that went out
without a good answer is read back.

The check a change made ready when it was sent reads it back as it is sent. Later,
`aula_connect/unsettled/check` and `check_change` make the change ready again from its kept arguments,
sending nothing, and read with its check (`family_actions.check_listed`): nothing of a change is
kept in memory, so a check works the same after a reload or a restart. Three checks hold to what was read
before the change was sent (`Prepared.baseline`, a `family_actions.Baseline`): what they hold to
is kept as plain data with the change listed unsettled - ids and times, never a credential - and
the check is made again from it; without it they answer `unknown`. A reply is held to the
thread's newest message before it, its id and time; notifications cleared to the parts of Aula
cleared and the time before it; and an album's pictures marked seen to the ids of the pictures it
sent.

A check only reads, so it never applies a refusal that guards sending. Each `prepare_*` reads
what identifies the change and what reads it back apart from what decides whether it may be
sent: a refusal found in what was read - a day that can no longer be planned (passed, a vacation,
closed, a time outside the hours), the guardian's custody of the child, a vacation request Aula
no longer lists or lists as another child's, a thread gone or closed to replies, or marked sensitive where it is to be read,
an event gone, a name who fetches gone, a time no longer booked - is `Prepared.refused`, which
`run` raises before a send and a check (`family_actions._part`) passes over. So a series whose first day has
passed, or a plan whose day was given a vacation since, still reads back done. Where the read-back
cannot be made without what is gone - a plan of a child Aula tells no presence configuration for,
a vacation request gone or no longer the child's, a thread gone - the check answers what is
known: `unknown`, as Aula shows nothing it could be held to. The check is asked only where the
change is shown to the user, and still takes its arguments as its schema validates them, and the
entry's child; and a kind of
notifications no part of Aula clears is refused as an argument, as the schema refuses one, for
it never could be sent.

What is read back is what the change touches: the child's presence today for a sick report and
taking it back (in Tabulex, its absence today, `unknown` where Tabulex does not tell it); the
children's vacations for one registered or deleted; the day's plan,
equal in type, times, repeat and every other part given, and the repeating plan no longer on the
day it ends from, held to what the change sent as the child's presence configuration lets it be
sent - not to what was asked, as a time the institution sets or no way home is not sent; the
names who may fetch the children, compared with their spacing collapsed, as Aula trims a name;
the guardian's answer and numbers on the event, of the occurrence answered, and the child's time
booked, or none after declining; the guardian's newest message in the thread, newer than the
thread's newest message before the reply and holding the text sent as plain text, after which a
reply found done marks the thread read to that message - `unknown` where the thread told no
newest message. A sensitive thread's messages are never read, as Aula asks: its newest message
as the list of threads tells it is held to the one before the reply and to the text sent, not done
where nothing is newer and `unknown` where what is newer cannot be told to be the reply; the request's days as answering it sends them, the times only of a day the child
comes where the request asks for times; and for a thread read or unread, a post, an album or a
picture seen, and notifications cleared, the thread's own read mark or Aula's badges, read anew -
for an album's pictures seen, only the badges of the pictures sent; for notifications cleared,
only the badges of the parts of Aula cleared, and none made after the change. A refusal before sending, such as `service_validation_error` or
`slot_taken`, is no error of Aula's and reads nothing back.

Whenever a change is found done - Aula answered it well, reading it back after an error found it,
or `aula_connect/unsettled/check` and `check_change` found it later - what it touched is read again, in the
background, by the same hook (`Prepared.after`): the children's plans after a plan, a name who
fetches or a vacation; the presence today after a sick report; the threads, and the notifications
where they changed, after a reply or a read mark; the calendar's events and the notifications
after an answer or a meeting's time; the vacation requests and the notifications after a request
answered; the notifications after a post, pictures or notifications marked. The answer does not
wait for it, and nothing is sent to Aula for it. Found not done, or where that cannot be read,
nothing is read again. A listed change found done is listed no more, so a later check of a change
held to what was read before it was sent answers `unknown`.

A change found done is also finished alike, whichever found it: what is remembered of it and what
it tidies after it in Aula (`Prepared.finish`) runs once it is found done by Aula's answer, by
reading it back after an error, or by a check made later. So a sick report taken back is forgotten,
and a reply marks its thread read to it and is remembered as the child's, however it was confirmed.

## Unsettled changes

A client's own record of what it sent lives with that client, so a reload or another client would
not know of a change that may have gone, and would offer it again. Aula Connect is the one owner
of what is unsettled (`unsettled.UnsettledChanges`, one for every entry,
`unsettled.unsettled_of`), and of what clashes: a client decides neither.

### Listing a change

Every change `family_actions.run` sends, from a websocket command or an action alike, is made
ready, refused (`not_found`, nothing sent or listed) where its entry was unloaded or reloaded
meanwhile, whatever making it ready raised, as it would be sent through runtime data gone. Then,
in one synchronous step, the lock is asked (`UnsettledChanges.blocking`), a refusal of making it
ready is raised, and the change is listed (`UnsettledChanges.async_add`), so that no change sent
meanwhile can pass the lock before it is listed; it is written before it is sent, so that a
restart after the send still knows it, and where that write fails it is refused (`not_written`)
and not sent, as Home Assistant's Store only logs a failed write (`unsettled.WriteFailedError`).
Its status is `sending` while the call is out, `unknown` once it ends `outcome_unknown`, and
`checking` while a check reads it back. Aula's good answer, and a refusal for sure (any error of
the change but `outcome_unknown`), list it no more at once, keeping by its id for 24 hours that it was `done` or
`not_done`, so that a request it held back as the same is told what became of it. A read back that finds it done or not done - at the send,
after an error, or by a check - settles it: `done` or `not_done`, it stays listed a minute
(`unsettled.SETTLED_STAY`), so that every subscriber is told the outcome, then goes; the time it was settled is
kept with it, and what it was settled as by its id for 24 hours. A change the entry refuses before
sending, or has nothing to send for, is never listed. A change and its check are given the
entry's runtime data, taken once by the websocket command or the action before anything awaits,
and nothing they reach takes the entry or reads its runtime data again - a test walks every
function `run`, `check_listed`, `requested` and each `prepare_*` reach and fails for one that
does. The runtime data knows its entry's id and whether the entry is loaded with it still
(`AulaRuntimeData.loaded`, false from the moment the entry begins to unload). Once Aula has
answered a send, the answer is Aula's, told to the caller and settling the list, though the entry
was unloaded meanwhile; a send that went out without a good answer once its entry was unloaded is
`unknown`, unread, and stays listed. A send cancelled once it is out stays listed `unknown`; one
cancelled before is listed no more. What the change touched is read again only while the entry is
loaded with the same runtime data, and a failure to read it again is logged alone. What a finish
remembers of the family - a sick day, the thread written in - goes to the memory of the entry as
it is when the answer comes, found by its id (`family_actions.current_runtime`): that of the
runtime data it was reloaded with, and none where it was removed, so that a removed entry's Store
stays removed.

Each is listed with an id (a ULID of Aula Connect's); `request_key`, the sending user's key of
the call, null for an action; its command without `aula_connect/`; its arguments as validated - the
message's id, type and `request_key` left out, the entry's as `entry_id`, dates and times as ISO text
(`unsettled.as_sent`); when it was sent, in UTC; its status; the Home Assistant user who sent it,
null for an automation, told to no one; the children it is a change of (`unsettled.children_of`);
`about`, what it is about, for placing it (`clash.about`), every key kept and null where it does
not apply: `start` and `end`, its first day and the day after its last, `repeat` for a
change of a child's plans, so that each day of a series can be placed, and `event_id`,
`occurrence`, `thread_id`, `post_id`, `album_id`, `vacation_request_id` and `kind`, and, as it is
told, `days`, the dates within the days a plan subscription takes from its `start` that a change
of a child's times covers, a series on each date it repeats on (`listing.days_of`); its arguments
and `about` are kept by the names and ranges the API has, so that a client reads them as it sends
them; `title`, what Aula calls what it changes where making it ready read that - a
thread's subject, a vacation request's title - as no call is added for a title; `touches`, what
it alters in Aula; `same`, what it does; `baseline`, what its check holds to that was read before
it was sent, null for most; `parts`, what a read back found of each child, `done` or `not_done`
by the child's id; and `settled`, when it was settled. Every command is declared once
(`unsettled.DECLARED`): a change of the child's in Aula, or one of the login's own, its right, and
what tells what it does there; a test fails for a change the websocket API or the actions register
that is not declared. The children of a change of the child's are those its arguments name, or
those `Prepared.children` read when it was made ready, where its arguments name none: the
children a vacation deleted is registered for, the child a name deleted is saved for. A vacation
deleted leaves out of them those whose device is disabled in every entry; where none of them is a
child the entry shows, it is refused (`vacation_not_found`), nothing sent: a sure failure, as every
change through an entry is asked for the children it shows. A listing keeps its children
for good: what is loaded never changes them.

### Same, and clash

Two changes are the same where they do the same in Aula (`unsettled.same_change`, the table the
README gives): all the read back compares counts - a meeting's time with its index, an answer
with the adults and children coming, every field of a day's plan - and the routing hints, such as
a thread's page, are left out; a meeting declined is the same with or without the time booked.
The entry is left out where the change is the child's in Aula, whoever sends it, and kept where
it is the login's own: a reply, a thread's read mark, notifications cleared, a post, an album or
a picture seen, and the guardian's answer to an invitation.

What a change alters is worked out when it is made ready (`clash.touches`): a list of touches,
each a `key` naming the thing, a `part` of it or none for the whole, its days, or a child's plans,
and the child whose part of the change it is, none for a change of the login's own. Two changes
clash (`clash.clash`) where a touch of each has the same key, parts that are equal or either
absent, and days that overlap or either absent; a child's plans clash where two series share a
day, a series covers a day, or both touch one plan. A touch may only rely on its thing (`uses`), as
a plan fetched by a name relies on that name among those who fetch the child: it clashes with a
change of the name, never with another touch that only relies on it. The table is the README's. Making a plan, or
ending its repeat, ready reads the child's plans of that day (`get_presence_plans`, as Aula's
presence module reads them), for the series the day is in; a name deleted keeps the name it resolves. A reply's
part is its text on one line, a name's its words in lower case, and clearing Aula's overview clears both
`posts` and `file_scanning`.

### The lock

While a change is listed and not settled (`unsettled.OPEN`), a change that is the same as it, or
clashes with it, is refused, made ready but not sent (`UnsettledError`: `unsettled`, with the
placeholders `unsettled_id`, the listed change's id, and `same`, `true` where it is the same,
`false` where it clashes), so no client sends a change twice or over another, whatever it
remembers. The lock is per child: a child's touches hold back no more once a read back found that
child's part, though another child of the change is still unknown; a change of the login's own
holds back until it is found. A change that is the same holds back while it is listed unsettled,
whatever parts were found. Pack changes are Aula Connect's own, kept idempotent by their
`request`, and never listed.

### Who is shown it

`aula_connect/unsettled/subscribe` is per user, not per entry (`listing`). A change is shown to a
user where it could hold back a change of theirs, by the rule the lock holds back by
(`listing.needed`, the right of the change or of any change that clashes with it): a change of
the login's own, or one without children, through the login it went through; a change of the
children through any entry, loaded or not, with an enabled device of one of them, where the user
has one of those rights through it. What an entry has is read from the device registry
(`devices.entry_children`). Each change is told with `id`, `command`, `groups`, those of
`clash.KINDS` it belongs to, as `aula_connect/info` lists them by command in `change_groups`, so
that a client tells which changes clash where their groups meet, `entry_id`, the login it
went through, `status`, `sent`, `about`, `fingerprint` - a digest of it, equal for two changes that do the
same, for a client to find its own - `children`, those the user is shown it for, `found`, their
parts, and `title`, `comment` and `text`. A thread's subject and a reply's text are told only
where the user reads the messages through the login the change went through, and a comment only
where every child counted of the change is one the user is shown it for; each withheld is null
and named in `untold`. Who sent it is never told. Rights are read anew at each push, so a user who
loses a right stops seeing at once, and one who gains it sees at once.

### Reading back

`aula_connect/unsettled/check` and the action `check_change` take the change's id alone
(`family_actions.check_listed`). A change still `sending` is not read: the check answers
`sending`; one settled answers what it was settled as. Otherwise it is marked `checking` and read
back through the logins `family_actions.readers` picks: for each child counted whose part is not
yet found, a loaded entry with an enabled device of the child, the login the change went through
first, whatever rights the user asking has through it - the child is the same child in Aula for
every guardian, and the user is shown only their own children's parts. Each login reads its
children's part (`family_actions._part`): the change made ready again from its kept arguments,
the entry and its children in them, and read with its check; a change of the login's own is read
through the login it went through alone. Each part found is kept, written with the change
(`UnsettledChanges.async_found`); once every child counted has one, the change is settled
(`family_actions.settle_found`): done where every part is done, not done where any is not. A child
left out everywhere is not counted, so a change whose missing child is disabled settles at once. A
part no loaded login can read stays unknown, and the check answers `unknown` with the parts found.
Checks of one change at the same time read it once (`UnsettledChanges.async_read_once`), and the
read goes on where the caller that started it leaves. A check whose reading login is unloaded
meanwhile answers `unknown`. Arguments kept that no longer make a change read as `unknown`.

### A call's request

Each change a user's call sends carries `request_key`. Aula Connect notes it, by the user and the key, as
being made ready the moment the command arrives, in memory (`UnsettledChanges.async_begin`), and
keeps what became of it 24 hours in the Store (`unsettled.Outcome`): the answer, the error with
its code, translation key and placeholders, or the listed change it is or that held it back
(`family_actions.requested`). A change sent again with a `request_key` kept is answered as before,
never sent again: its answer, its error raised again, or, where only the listing is kept, as
Home Assistant stopped before the answer came, `unsettled` with the change it listed. What became of it is kept with a digest of
the command and its arguments: one sent again with other arguments, or as another command, is refused
(`request_conflict`) and sends nothing. One sent again while the first is made ready is refused
(`in_progress`). A
request cancelled before it is answered keeps nothing, and is told as never seen where it listed
nothing, as nothing was sent. `aula_connect/request/get` tells it to the user who sent it alone.

### The Store

The list is in one private Store (`aula_connect.unsettled`, version 2.3, the data `{"changes":
[...], "requests": {...}, "settled": {...}}`), read when the integration is set up, before any
entry, written at once when a change is listed - atomically, so that a failed write is known - and
a second after each change of status. A change kept in the form before, without what the lock
needs, is read with what can be worked out from its arguments. Version 1 kept the commands,
arguments and ranges as the API named them before; its migration (`unsettled.migrated`) renames
the commands and their arguments, makes a vacation's and a series' end the day after the last,
tells `about` anew and works out again what each change is the same as, and tells each outcome
kept as the API answers now - `after_error` in an answer, without the fields that only said it
was done, a mark's `marked` as `changed` or `notifications_deleted`, the kinds cleared one by one
with `threads_unread`, and the codes and keys of errors told otherwise now
(`unsettled.KEPT_ERRORS`). A reply about a child is `thread/reply` with its `child_id`. Version
2.1 kept the commands of the messages, the posts, the pictures and the notifications, and their
answers, by the names they had before; its migration (`unsettled.renamed`) renames those
commands, works out again what each touches and is the same as, and tells each outcome kept by
the names its answer's fields have now. Version 2.2 listed a picture shown and an album opened,
and kept each change's key as `request`; its migration (`unsettled.unlisted`, run after the
others for an older Store) lists those marks still listed no more, with their outcomes and what
they were settled as, and keeps the key as `request_key`. A mark settled before and no longer
listed cannot be told apart, as what it was settled as names no command: its outcome is forgotten
with the others within 24 hours. The outcomes need no change, as what became of a
call is kept by its user and key, and its digest leaves the key out. Removing an entry lists no more
the changes of the login's own sent through it, and writes the list at once; a change of the
children stays while an entry left has a device of one of them, loaded or not, enabled or not
(`family_actions.still_held`), as it may have gone all the same. Removing the last entry removes
the Store. When the integration is set up, a change kept from before that no entry sent and none
of whose children an entry has is listed no more. A send of the removed entry still out settles
the change by its id when Aula answers it, kept for another login or not. The Store each entry
kept on its own in the test builds before (`aula_connect.unsettled.<entry_id>`) is not taken over:
it is removed when the entry is set up. Read again at a restart, a change `sending` or `checking`
is `unknown`, as it may have gone, and one settled stays what is left of its minute. A change
listed for more than 7 days is no longer kept, when the list is read and at each midnight, and
logged by its kind alone; so are the outcomes of requests and of settled changes older than 24
hours. So is a sick report, or one taken back, of a day passed, and a plan whose days are over:
Aula tells only today's presence, so a sick report can neither be read back nor clash after its
day. The arguments, a reply's text among them, are never logged, and the diagnostics hold nothing
of the list.

## A child's day

The integration delivers whole facts for any child and date a client asks for; it never chooses the
day, nor how it is shown. A client chooses which date to show and how, and reads the facts as given,
combining no fields into a fact of its own: its next school day is `days_off.end` of a date
not attended, and lateness is its own comparison of its clock with `planned.entry`. The few
facts that are as of now - a date's `presence` ahead or passed, the pending vacation requests, the
sick report, what can be answered or planned - are computed anew at Copenhagen's midnight and sent
where they changed.

A child's day is a set of facts of one date (`child_day.py`): what kind of day it is and whether
the child attends, whether its school holds lessons, its institution's hours and closure, a holiday, a vacation, the lessons, the
plan, the presence and the run of days off it is in. Each fact is one pure function of what was read (`DayInputs`), made the
same for every reader: `aula_connect/day/subscribe`, `get_days`, the entities, the plans and the
children's listing. A date is never assumed to be today: today is a date like any other, passed
in, Copenhagen's. A fact whose input could not be read is null, never guessed.

**Dating.** The daily overview names no day, and on a day the institution is not open it tells
the last day the child was registered: seen on a real installation on Saturday 2026-12-19, the
institutions closed for the Christmas holiday, where two children were shown as gone home today
at Friday's check-out times. So each overview is dated once, as it is read (`dated_overview`),
on every path that reads it, and kept as the date's record in the family's memory (Store version
2: `records`, the status, the times, when it was read and whether after the close). It is dated
to the date of the read unless a closure covers it or it is a Saturday or Sunday without hours of
its own; a status brings only the times it stands for - none for
0, 1 and 2, the check-in for 3 to 7, both for 8 - and a status Aula does not know brings none. A
status 0 read after the close does not replace a record of 3 to 8, as Aula was seen to reset the
status after the day and keep the times. The location and the comment are kept in memory for
today alone. Version 1's undated times are dropped by the Store's migration.

**`care_day`** is whether the institution cares for the child on a date: false where a closure
covers it (a closed day in Aula, or hours marked closed), a vacation covers it, or it is a
Saturday or Sunday whose hours were read and are neither general nor specific; true where none
of these holds and the closed days, the hours and the vacations were read; null otherwise. It
never reads the calendar. Where it is false, the day has no plan and its presence is `off`. A child
Aula registers no presence of has no plan on a date Aula holds none of it.

**`kind`** is the first row that holds, in order; where a row is reached whose input was not
read, it is null:

| # | `kind` | Holds where |
|---|---|---|
| 1 | `vacation` | a registered vacation, or a request's answered day, covers the date |
| 2 | `school` | at least one lesson is held |
| 3 | `closed` | a closure covers the date |
| 4 | `unknown` | the hours are of a kind not known, or a lesson's status is not known and none is held |
| 5 | `open` | the institution is open |
| 6 | `weekend` | a Saturday or Sunday |
| 7 | `holiday` | a holiday of the calendar covers the date |
| 8 | `no_school` | a weekday, and the child has a timetable |
| 9 | `weekday` | a weekday, and the child has no timetable |

A weekday of row 8 that lies beyond the two weeks of the calendar read around today and after the
latest date on which any read of the calendar holds a lesson of the child is null instead: its
lessons are not in Aula yet, as before a school year's timetable is published, and a break must
never be given an end it does not have. The lessons of the two weeks around today are taken as
Aula's, so that today's kind, and the entities made of it, stay `no_school` through a break the
calendar names no holiday for.

`attends` is true for `school`, `open` and `weekday`, false for `vacation`, `closed`, `weekend`,
`holiday` and `no_school`, and null otherwise. Whether a child has a timetable is whether a held
lesson is in the calendar read around today or in the memory's last 60 days (`held`); false only
where neither has one and the memory covers 60 days, null until it does.

**`school_day`** is whether the child's school holds lessons on the date, whether or not the child
attends: a child taken out of school for a vacation has `kind` `vacation` and `school_day` true,
as its class goes on without it and its homework is still its own. It is true where a lesson is
held, and false on a weekend, on a holiday of the calendar, and on a weekday without lessons that
the timetable reaches, as row 8 above tells it. A closure alone does not make it false, as the
institution closed may be the after-school care alone. It is null where every lesson is cancelled,
as a school cancels them for a day out too, and wherever else it is not known: a reader in doubt
is told so.

**`presence`** is the first row that holds, in order: null on today where the overviews cannot be
read; `sick` or `absent` by the record's status 1 or 2, unless the day is no care day; the state
of a status 3 to 7, `gone` on a date passed; `gone` for 8; `unknown` for a status not known;
`sick` where the child was reported sick through Tabulex that day; `not_registered` where Aula
lists no overview of the child; `vacation`; `off` on no care day; `upcoming` after today;
`not_arrived` today by a status 0; `did_not_come` on a date passed whose 0 was read after the
close; null otherwise. Its `phase` groups the states: `expected`, `in_care`, `gone`,
`not_coming`, `none` and `unknown`. `since` is the first date of a vacation, or of a run of sick
or absent days, a date without a record continuing it.

**`days_off`** is the run of days off a date is in: an object exactly where `attends` is false,
null where it is true or null, so that it cannot contradict the date beside it. The run is the
longest stretch of consecutive dates whose `attends` is false; `start` is its first date and `end`
the first date after it, excluded, each null where the date beyond it is not known to be attended -
not read, or of `attends` null, which a run never steps over: a date not known inside a break splits
it in two, each with a null bound. `weekend` is judged by the dates' weekdays, never their kind:
false as soon as a date of the run is a Monday to Friday, true where both bounds are known and
every date is a Saturday or Sunday, null otherwise. `name` is the text covering the most dates of
the run, of a closed period's name and a holiday's title, trimmed: ties go to the earliest date
covered, then a closed period before a holiday, then the text; a vacation never names a run, as
its comment is the guardian's and a request's title the institution's question. Every date of one
run gets an equal object, whatever period was asked for, as each is made by one walk
(`days_off_of`) over the same inputs; the entities never compute it.

| The dates | `start` | `end` | `weekend` | `name` |
|---|---|---|---|---|
| An ordinary Saturday and Sunday | the Saturday | the Monday | true | null |
| A weekend registered as a vacation | the Saturday | the Monday | true | null |
| A weekend closed by a closed period | the Saturday | the Monday | true | the closure's name |
| A closed Friday and the weekend | the Friday | the Monday | false | the closure's name |
| A closed Wednesday | the Wednesday | the Thursday | false | the closure's name |
| The Christmas break, lessons again on Tuesday 5 January | 19 December | 5 January | false | Juleferie |
| The summer break, the new year's lessons not yet in Aula | its first date | null | false | its name |

It follows `attends`, while presence's `off` follows `care_day`, so the two can differ: a holiday
on a weekday at an institution that lists no hours is a day off, but a care day.

**Reading ahead.** A run's bounds are known only as far as the hours and the calendar were read.
Each child's calendar is kept a week at a time, from Monday to Monday, for every reader of the
child alike: each week of its days subscribed to, read again when the calendar coordinator reads
the child's events anew, or once a day, what the coordinator holds taken from it and the rest read
in as few calls of at most three weeks as fit. Where a run of days off holding a weekday reaches a date
beyond what was read, or a weekday without lessons after the last lesson read, the hours and the
calendar of up to three weeks after it are read, again where that run reaches further, at most
three rounds and never more than nine weeks ahead of the dates subscribed to: a plain weekend reads
nothing. The first answer of a subscription waits for it, a later change of the run reads it in
the background. Each subscription, and each `get_days` while it answers, holds the weeks ahead its
runs reached when last followed: up to the date after each run, or, where the lessons after it
tell that date or a weekday of the run, up to the first lesson read after it. A week held is read
again, hours and calendar together, once a day, and only then. A week no longer held is dropped a
quarter of an hour after it was let go of, so that a client subscribing again meanwhile reads
nothing, and a week gone by is dropped and never read. A read that fails leaves the bound null and
is tried again a quarter of an hour after. Nothing is read backwards: a run's `start` is null where
the date before it was not read.

## Planned coming and going

A child's plans in Aula's presence module (its Times tab), who may fetch it, and what keeps a day from being
planned are part of its day: every user may read them. They are kept in memory alone, per entry
(`PresencePlans`), never in the diagnostics, and read only while a subscription
listens to them: per child, its presence configuration (the ways home it is offered, and which times
the guardian may set), who may fetch it (`presence.getPickupResponsibles`), its vacations and its
institution's closed days; per week subscribed to, its plans (`presence.getPresenceTemplates`) and its
institution's hours. A part is read when a subscription starts and it is a quarter of an hour
old, and once a quarter of an hour while one listens, for every subscriber alike, while the data
coordinator lists the child: one Aula lists again is read at its next round. A read keeps what it
read only where all of it could be read; one that fails keeps what was read before and is tried
again a quarter of an hour after. Of each week read, only what each day was planned with - the
entry and exit times and, where the child is fetched, the name who fetches it - is written to
disk, in the family's memory (`FamilyMemory`), kept 60 days, a day on vacation left out: a week
read again replaces what it said. From it the plans tell `often`, every time of coming, of
going and name who fetched the child, each with how often and when it was last used, the most
used first and the last used first among those used as often, for a client to offer. Aula tells a guardian the child's
presence of today alone, in its daily overview; each read is dated and kept as the day's record
(see [A child's day](#a-childs-day)), so that the presence of the days gone by is what Aula last
told of each on the day itself. While a child's days are subscribed to (`aula_connect/day/subscribe`),
their weeks are subscribed to here as the plans' are, with the child's calendar of each week and
the hours and calendar of the weeks ahead that a run of days off reaches, which never set the
plans nor go to the family's memory. A change made through Aula Connect - a plan, a repeat ended, a
name added or deleted, a vacation registered or deleted - forgets what of the child is not
subscribed to and reads what is again, in the background; a read it overlapped keeps what it read, as due to be
read again.

Aula's portal keeps a day from being planned that has passed, is in a weekend, is more than a
year ahead, is closed, or is on vacation, and holds a time the guardian may set to the
institution's hours that day, both included, where it tells them (`general_opening_hours`,
`specific_opening_hours`): the entry time, and the exit time or a self-decider's interval. The
library checks the rest - custody, the way home offered, the times in order, the comments' length
- but not these, so before a plan is saved, the day's hours, the closed days, the vacations, the
configuration and the day's plan are read anew, with who may fetch the child for `picked_up_by`
and whom it may go home with for `go_home_with`, and a day or a time they refuse is not sent
(`service_validation_error`, a `plan_day_` key or `plan_outside_hours`).

Every check a client would make of a change before sending it is made here instead, as a pure
function over what its `prepare_*` reads anew, raising `RefusedError` with the key and exactly
the placeholders the contract declares for it, in the order a client would find the problems:
`check_plan` (a field the plan lacks, times out of order or outside the hours, a repeat's end, a
name to add, a child to go home with not listed), `check_pickup_name`, `check_vacation`,
`check_request_answer` (which reads the hours of the request's period) and `check_event_answer`
(which reads the event first). The library's own `ValueError`s stay the last guard, as
`invalid_request` or `event_not_answerable`. A plan is then built as Aula's portal sends it
(`build_plan_request`): without what the institution does not offer and the times the way home
does not take, and a single day of a series (`scope` `day`) as not repeating, with the series'
end. A name to fetch the child that matches, by its `name_key`, no guardian and no name saved for
it is saved first (`presence.savePickupNames`), in the same change, as the portal does; a change
whose name is saved but whose plan is not is read back by its plan. `pickup/create` of a name
every child asked has already sends nothing, and is done.
A child to go home with is the listed one Aula names as the client wrote it, name and group, or
else the one listed child alone with its `name_key`, and is sent as Aula names it; where two share
the name, the name alone is refused, as it names neither.
That a repeat overwrites the plans its overlap names is Aula's text, not yet tried on a real
account.

## The things to bring

The family's standard of what to bring and its changes are one list of rules, kept with the
things they name in a private Store per entry (`aula_connect.pack.<entry_id>`, version 2), removed
with the entry, and never read from Aula. A rule without days is the standard's: its `id` (a
ULID), `where` (a thing, a subject or the day), the `things` brought there in order, and `reach`
(`all`, `only` or `except`) with `children`. A rule with days is a change: its `id`, `children`,
`start`, `end` (the first day it no longer applies, null for until further notice), `kind`,
`where`, `thing`, `replaces`, `author` (the Home Assistant user's name, or null) and `created`.
The rules with days win over those without, and of two of one part the latest start wins. A thing
is its name, known whatever its capitals, and its `icon` or null, in the store's list of things,
the same wherever it is brought, so a child who cannot read still sees what to pack; a thing no
rule names any more is forgotten. The store also keeps the keys of the calls that changed it, by
user, with the digest of what they were sent with and what they answered, for a day: a key older
than that answers nothing, and is left out at the next midnight or load.

A change to the standard is applied for each child chosen, in turn, rule by rule in the event
loop, so nothing comes between reading the rules and saving them (`packing.standard_applied`):
the things the child brings in that part are worked out from the rules reaching it; where adding,
removing or replacing changes them, the child is taken out of those rules - a rule for no child
left deleted, one for every child turned into every child but it - and put in the rule of that
part bringing just what it then brings, or in a new one for it alone. Adding what is there
already, or removing what is not, changes nothing. Only rules without days are changed: a change
until further notice made before keeps applying, as it is a change to the standard.

An entry of minor version 8 or older kept the standard in its options (`things` and `packing`).
Its migration to minor version 9 moves it into the store, before the changes kept there, and
takes it out of the options: what a thing holds becomes rules of that thing, grouped by who they
are for, and each packing rule a rule of its subject; a thing's text is dropped, and a thing no
rule names is not moved, as the store keeps only the things its rules name. A store that holds a
standard already has nothing moved into it again, so a migration run twice moves it once.
Version 1 of the store kept the changes alone, each with an `icon`; they become rules with days,
and each icon the icon of the thing the change brought, the change made last deciding, the
options' own icon first; a store of version 2 is read as it is.

A change is a change to one part of the standard for a child: (where, replaces) for a
replacement or a removal, (where, thing) for an addition, so that a replacement, an addition and
a removal of one thing in one place compete as one. Of the changes of a part for a child covering
a day, the one with the latest `start` applies, and of two with the same `start`, the one made
last; a dated change inside an open-ended one therefore applies on its own days alone. An
open-ended change ends the day before a later open-ended change of the same part for the same
child starts (`until` tells the first day it no longer applies), and a change is kept until 14 days after its last day for any of its
children, then left out when the entry loads and at midnight. A change is applied to the
standard, never to another change.

A day is worked out (`packing.day_pack`) from the rules for the child and the subjects of the
child's lessons held that day, in their order: a lesson whose `status` says it is cancelled is
not held. A subject is matched by its key: the title without a class marker ("3.B IDR"), its
abbreviation turned to the subject's name by the Danish subjects built in, then lower-cased
without spaces, dots, slashes or dashes. Names a client gives subjects of its own are not known
here, and change nothing of what is packed. A thing of a subject is decided by the later of the subject's
change and the day's; the subject's additions come after its rule's things, then the day's own
additions, which apply on a day with lessons held, or where the change is for that one day. Each
thing is shown once, first come first, with what it holds for the child one level deep, the
changes to the thing applied; a thing that holds itself at any depth is left out of what it
holds. Making a change takes `pack_changes`; reading the days takes no right, as the children's
days are no right.

## Ticks

What the weekly plan marks as important can be ticked done, and each thing a child brings ticked
packed, at home alone: Aula is never told. Both are in the family's private Store
(`FamilyMemory`), kept 60 days by the day they are for and removed with the entry. A task's tick
is by its id, with its due day; a thing's by the child, the day and the thing's key, its name
ignoring case and the spaces around it, so that a thing is packed for that day alone and the next
day it is brought starts unpacked. A thing that holds others, such as a bag, is one tick: what it
holds is not ticked apart.

Ticking takes no right, as reading the children's days takes none: the children tick on a shared
screen, which is a user with the shared set. Ticking done is checked against the day:
only a task the weekly plan marks important for that day, read as the week's subscription reads
it, or a thing the child brings that day; taking a tick back is not, so a tick left on a task or
a thing that has since gone can still be taken back. A tick that changes nothing saves and tells
nothing. Every tick is told to the memory's listeners, so the week's subscriptions and the
to-do list of what is important follow a tick made in either.

## Actions with responses

Everything the websocket API sends but the contact lists, an automation or a script reads through an action that
responds (`SupportsResponse.ONLY`), as `calendar.get_events` does, with the same right as the
websocket command: the user calling's, a script's or an assistant's that of the user it runs for, and an
automation's the shared set (`access.rights`). Every action that changes something - in Aula or
in what Aula Connect keeps - responds where asked (`SupportsResponse.OPTIONAL`) with what its
websocket command answers, and is done all the same where not asked; an action that only reads
always responds. The contract states each action's fields, response, right and error keys.

An action about a child names it as Home Assistant's own actions name a device: by `device_id`,
the child's device, chosen in the action's form from the integration's devices
(`helpers.service.async_get_device_and_config_entry`, main devices left out). Home Assistant
refuses, with its own errors, a device it does not know, a login's own device, a device of
another integration and one of a login not loaded; the integration refuses as `device_not_child`
a device of its login that is no child's, and as `child_not_found` a child's device disabled and
a child of another login than the `config_entry_id` or the other devices named. An action about several children takes a list of
devices, all of one login. An action about the login, or about what Aula names by an id of its
own - a vacation, a thread, a post, an album, an event's invitation - takes `config_entry_id`;
`get_event`, `get_threads` and `reply_to_thread` take a child's `device_id` beside it, where one
is meant. A `config_entry_id` is resolved as Home Assistant resolves one
(`helpers.service.async_get_config_entry`), so that a login unknown, another integration's or not
loaded is refused with Home Assistant's own errors, however it is named; `entry_not_loaded` is
left to a change whose login is unloaded while it is made ready. The ids are those the websocket
commands take, as text too, as a template renders them.

`get_event`, `get_opening_hours`, `get_vacations`, `get_vacation_requests`, `get_plans` and
`get_packing` take no right, as the children's days are no right; `get_posts`, `get_post` take
`news_read`; `get_albums`, `get_album`, `get_media` `gallery_read`; `get_threads`, `get_thread`
`messages_read`, but `get_threads` with a child `messages_reply`, as `aula_connect/child/thread/list`
does; `get_notifications` `unread`. The
changes sent to Aula take the right of their websocket command and are sent by it
(`websocket_api.send_change`), once, with the same read-back and listing; `report_sick`,
`undo_sick`, `add_vacation`, `delete_vacation`, `answer_vacation_request`, `reply_to_thread`,
`mark_thread_read`, `mark_thread_unread`, `mark_post_seen`, `mark_album_seen`,
`clear_notifications`, `save_plan`, `delete_plan_repeat`, `add_pickup`, `delete_pickup`,
`answer_event`, `book_meeting_time`, `move_meeting_time` and `decline_meeting` each send the
change of their command. `add_pack_change`, `update_pack_standard`, `set_pack_thing_icon` and
`delete_pack_change` take `pack_changes` and change what is brought as the commands do, the
author of a change the user calling, or null for an automation; they keep no call's key, as an
action has none. `get_packing` takes a child and a `date`, and answers as the week's
subscription does for that day alone. `get_plans` answers as the plans' subscription sends,
reading what is a quarter of an hour old; `get_plan_overlap` and `get_go_home_with` take
`presence_plans`. `get_threads` with a `page` answers as `aula_connect/thread/list` does; it
takes a `page` without a child alone and `thread_ids` with one alone, and refuses the others as
`threads_child_or_page`, as each belongs to one of its two commands. `get_thread` with a `page`
looks for the thread as `aula_connect/thread/get` does with one;
`get_album` takes a `page` as `aula_connect/album/get` does. What is unread is in an answer only
for whom may see it.

`read` and `probe_widgets` are an administrator's, refused to any other user (`Unauthorized`) as
Home Assistant's own administrator actions are. Home Assistant's
`helpers.service.async_register_admin_service` would register them so, but its schema parameter
is not fully typed for pyright's strict mode, so the integration wraps them in the same check
itself.

They answer from what the coordinators hold, and read only where the coordinator's own rule
would read on a subscription (`async_fresh`): the news where none listens to it, the albums once 45
minutes old. The threads, the vacation requests and the
notifications are the data coordinator's, as last read. An event, a vacation request's days, an
album's pictures, a thread's messages, the opening hours and the vacations are
read as the websocket commands read them. `get_post` reads one post alone (`posts.getById`), which may tell
Aula the post was read; nothing else does, and its description says so. `get_media` reads one
picture alone (`gallery.getMediaById`). Home Assistant keeps what an action responds with in an
automation's trace; the integration writes none of it to disk itself, and the attachments of
the posts and the messages are told there without Aula's links, `url` and `thumbnail` null, with
Home Assistant's own addresses of them alone.

Some websocket commands have no action, as they serve a client's screen and not an automation:
`aula_connect/week/subscribe`, whose day an automation reads with `get_packing` and the
calendars; `aula_connect/notification/list`,
whose items an automation reads with `get_notifications` and the event entities; the ticks
(`aula_connect/task/tick`, `aula_connect/pack/tick`), which the to-do lists of what is important
tick; `aula_connect/refresh`, as the read actions read where their coordinator's rule says; and
`aula_connect/album/mark_opened` and `aula_connect/media/mark_seen`, which mark what a person
opens on a screen, as Aula does, and `mark_album_seen` marks an album seen at once. Nor do these,
each for its reason: `aula_connect/info` and `aula_connect/request/get`, a websocket client's own
protocol, as an action has no call's key; `aula_connect/child/subscribe`, as an action names a
child by its device, chosen through the device selector; `aula_connect/unsettled/subscribe`, as
`check_change` reads one listed change by its `unsettled_id`; and `aula_connect/pack/preview`,
which previews a change before it is kept, as `add_pack_change` and `update_pack_standard`
respond with what they kept. The contact lists have none, `aula_connect/contact_group/subscribe`
and `aula_connect/contact_group/get`: Home Assistant saves what an action responds with in an
automation's or a script's trace, on disk, and other families' names and contact details are kept
in memory alone.

## Tests

The tests set up entries against a made-up Aula account (`tests/fake_aula.py`), a stand-in for
the library's client, and read the entities through Home Assistant: their states, and the
calendars through the `calendar.get_events` action. The login flow runs with a stand-in MitID
client. One test runs the whole way on the real libraries: the setup's MitID login through the
library's simulated Aula login chain (`aula_connect.testing`, with `mitid_connect`'s simulated
MitID behind it), and the entities read from its simulated API. Every change sent to Aula is
run against the simulated Aula too, told to answer its write with an error after doing it,
without doing it, or with nothing readable after it, and checked again with `aula_connect/unsettled/check`
(`tests/test_read_back.py`). A test checks that the README
names every entity and attribute there is, and no other.

The tests hold the integration to the API's contract, `api/aula_connect.api.json`
(`tests/contract.py`, `tests/test_contract.py`): the websocket commands and actions registered are
the contract's; the request of each command, converted to JSON Schema by probatio, is the
contract's, and its examples are taken or refused as they say; every answer, event and error a
command sends in any test, and every response and error of an action, is validated against the
contract, an error's code and translation key among those it lists and its placeholders those the
key declares; the error keys are translated; the groups of changes are the clash table's; the
limits and enums are the code's; the entities and attributes are the README's; and
`docs/websocket-api.md` is what the contract generates. A test marked `transcript` compares its
websocket exchanges with the named case in `api/transcripts/`, written anew with
`AULA_CONNECT_RECORD_TRANSCRIPTS=1`. Each revision is kept in `api/released/`, and a later
contract of the same API may only add to it: no command, action, field, enum value, entity,
attribute or placeholder removed, no request field made required, no answer field's type,
nullability, pattern or format changed and no answer's bound loosened, no closed enum changed, no
limit tightened, no right, error code or action response changed, and no new ending of a
subscription.

Unless a test is marked
`fresh_install`, the entity registry holds the made-up account's entities as an installation from
before the children had devices had them, so the tests read the entity ids such an installation
keeps; the entity ids of a new installation are held by a test of their own, in English and in
Danish.
