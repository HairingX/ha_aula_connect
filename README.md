# Aula Connect

**Quick start:** a ready-made dashboard for Aula Connect, with the children's day, what is
important, the week, coming and going, news, pictures, messages, contacts and notifications, is
available as [Aula Connect Card](https://github.com/HairingX/ha_aula_connect_card). Install it through HACS
after this integration, and update both together.

A Home Assistant integration for [Aula](https://www.aula.dk), the platform Danish schools,
after-school clubs and day care use to talk with parents: presence, messages, calendars and
weekly plans. Aula Connect logs in to Aula with your MitID, as you do on aula.dk, and shows
what Aula says about your children in Home Assistant:

- whether each child is checked in, checked out, sick or on a trip, and since when;
- whether there are unread messages, posts, calendar events, photos or presence requests, and
  an event for each item Aula notifies of;
- calendars of the school's events, the weekly plans, the class's birthdays and the newsletters;
- each child's picture, what its weekly plan marks as important as a to-do list, whether it has school today and
  tomorrow, when its school starts and ends, and the vacation requests waiting for an answer.

On a user's explicit action - an action called, or a command sent through its websocket API - it
can also change things in Aula: report a child sick, register or delete a vacation, answer a vacation
request, and reply in a thread to the teachers. See [Changing things in Aula](#changing-things-in-aula).

Aula itself, the login and the API, is reached through the library
[aula_connect](https://github.com/HairingX/aula_connect).

## Use cases

- Get a notification on your phone when a child is checked out of after-school care.
- See on a wall tablet who is at school and who is at home.
- Show tomorrow's weekly plan, and what is important for it, on a family screen in the evening.
- Get told when a new message or post arrives in Aula, without the Aula app.

## Requirements

- A parent login to Aula through MitID, with the MitID app on a phone.
- Home Assistant 2026.11.0 or later, with HACS.

## Installation

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=HairingX&repository=ha_aula_connect&category=integration)

1. In HACS, add `https://github.com/HairingX/ha_aula_connect` as a custom repository of the
   type Integration, or use the button above.
2. Download Aula Connect, and restart Home Assistant.
3. Under **Settings > Devices & services**, select **Add integration** and choose
   **Aula Connect**.
4. Fill in the two fields below and select **Next**. A page with a QR code opens; if it does not,
   use the link in the dialog.
5. In the MitID app on your phone, scan the QR code and approve. If your MitID has more than one
   identity, choose it on the page.
6. Choose the person who uses this login - you are offered - or leave it empty for one everyone
   in the home uses alike. Where you choose one, choose what they may do, then what everyone else
   may do. The [options](#options) change it later.

The QR code must be scanned from another screen than the phone with the MitID app on it: open
the setup on a computer or tablet, or open the link on one.

### Setup fields

| Field | What it is |
|-------|------------|
| Name in Home Assistant | What this Aula login is called in Home Assistant, `Aula` unless you change it. The entity ids start with it, such as `sensor.aula_alma_school_presence`. Each login needs its own name. |
| MitID user ID | The user ID you log in to MitID with. It is used only to start the MitID login. |

Each MitID account can be set up once. Two parents with their own MitID can each set up their
own login under different names.

### Options

Under **Settings** > **Devices & services** > **Aula Connect** > **Configure**, you choose whose
login this is, and what may be done through it; the last page, **Help develop Aula Connect**, asks
whether to be told when Aula sends something new, which is off unless chosen. The family's
[things to bring](#things-to-bring) are not options: they are changed through Aula Connect's API.

**Person** names the person the login belongs to. Their user - its owner - has the owner's
rights; everyone else has the shared ones: the other users and an automation,
which Home Assistant runs without a user. A script or an assistant acts as the user who starts
it or speaks to it, as Home Assistant gives it that user's context: a script the owner starts may
do all the owner may. Leave it empty for a login everyone in the home uses alike: then everyone
has the shared rights. A login whose person is gone, or is no user, has no owner until it is
chosen again.

The children's days - their timetable, week plan, events, birthdays, opening hours, presence and
vacations, the vacation requests waiting for an answer, and their planned coming and going in
Aula's presence module with who may fetch them - are always read, for every child
whose device is enabled, and every user sees them. The rest takes a right:

| Right | What it lets be done |
|-------|----------------------|
| See what is unread | Seeing what is unread - posts, pictures, threads, notifications - and its counts. |
| Read news / Mark news seen | Reading the posts; telling Aula a post has been seen, as opening it in Aula does, so that it is no longer unread there. |
| See pictures / Mark pictures seen | Seeing the albums and their pictures; telling Aula an album and its unseen pictures have been seen. |
| Read messages / Mark messages read or unread / Reply to messages | Reading the threads and their messages, but those marked sensitive; telling Aula a thread has been read, or has not, as Aula's "mark as unread" does; replying in a thread, to everyone in it. A new thread is never started. Once a reply has gone, the thread is marked read to it and Aula's notifications of its messages are deleted, as writing in Aula leaves nothing in it unread. |
| See the class's contact lists | Reading the children of the children's groups - their class, their after-school club - by name, as Aula's portal lists them, each with its guardians, what each is to the child, and what they let Aula show of how to reach them: address, phone numbers and email, and the pictures Aula has of the children and the guardians. A list is read when it is opened and kept in memory for a week after, never on disk, and in the diagnostics only pseudonymised, as every answer of Aula's is. Every child of the group is listed, the household's own marked as such, so that the whole class is seen. |
| Report sick | Reporting a child sick today, and taking it back where that can be done. At some institutions a sick report cannot be taken back. |
| Report vacations and days off | Registering a vacation or a day off for the children, and deleting one. |
| Answer vacation requests | Answering an institution's vacation request, day by day. |
| Clear notifications | Clearing Aula's notifications of a part of Aula, or of all of it, as Aula's "clear notifications from" does. |
| Plan coming and going | Planning in Aula's presence module when a child comes and goes, and how it goes home - fetched by someone, deciding itself within an interval, sent home, or going home with another child - for a day or repeating every week or every other week, and ending a repeat; adding and deleting the names of those who may fetch the children; and reading the children a child may go home with, which names other children. Aula lets only a guardian with custody of the child do it. |
| Answer invitations and book meetings | Answering the guardian's invitations to events in Aula's calendar - attending or not, with how many adults and children come where the invitation asks, for one occurrence or the whole series where Aula lets it - and booking, moving and declining a time of a meeting, such as a school-home meeting, for a child. Declining a meeting declines it for every guardian of the child, and no time can be booked after. Aula's notifications of the invitation are left as Aula leaves them. |
| Change what is to be packed | Changing the family's standard of what to bring, a thing's icon, and what a child brings on some days ([the changes](#things-to-bring)). They are kept in Home Assistant alone; nothing is sent to Aula. |

The owner may do all of it until you take some off. Everyone else, whether the login belongs to
someone or not, may read the news, the pictures and the contact lists, and change what is to be
packed, until you choose otherwise: nothing that is unread, not the messages, and no change in
Aula, as what is done is done in the guardian's name. A login whose rights were chosen before
"Change what is to be packed" came gets it in both sets; one whose rights were chosen before "Plan coming and
going" or "Answer invitations and book meetings" came gets it for its owner alone. Anything can be shared. Marking seen or read, and clearing notifications, take
"See what is unread" in the same set too, as they act only on what is unread: the options refuse it
otherwise.

A user without "See what is unread" sees everything as read. A vacation request waiting for an answer
is the children's, and is shown with their days.

The entities are every user's in Home Assistant, so they tell only what is shared: the children's
entities are always there, the login's entities of what is unread only where "See what is unread" is
shared, and they are removed once it is not. The events of the messages, the posts and the pictures
are there only where reading them is shared too. An unread message's subject, text and
recipients, and an unread post's title, are told only where the messages and the news are shared
to be read. What no one may do is not read from Aula at all. A login set up with a release before
its rights shares what is unread, so that it keeps those entities; the rights chosen in a test
build are not taken over, and are chosen again under **Configure**.

The rights apply to everything that goes through Aula Connect: the websocket API, the actions,
the entities, the automations. They are not a lock on Home Assistant itself: an administrator can
change them under **Configure**, and whoever reaches Home Assistant's files or backups reaches the
login too.

Two logins of the same family - each parent's - each give the children's entities; disable the
ones you do not want under **Settings > Entities**. To leave a child out, disable its device (see
[Entities](#entities)).

The login is reloaded when whose it is or its rights change.

The actions that read Aula as it answers, to find faults - `read` and `probe_widgets` - take no
right: they are an administrator's, as they can read everything in Aula, the messages too.

### Coming from the Aula integration

Aula Connect is a new integration under the domain `aula_connect`, and does not take anything
over from the Aula integration (`aula`). To change over:

1. Delete the Aula integration under **Settings > Devices & services**, and remove it in HACS.
2. Set up Aula Connect as above, with the name `Aula`. The login's entities then get the same
   entity ids as the Aula integration's had. A child's entities are named after the child's
   device, such as `sensor.aula_alma_school_presence` where the Aula integration had
   `sensor.aula_presence_alma_school`; to keep what uses it, such as an automation, as it is, give
   the entity its old id under **Settings > Entities**.

## Entities

Every login gets a device, named as the login, and under it a device for each child at each
institution Aula lists it at, named by the child's first name and the institution's name, such
as `Alma · School`. A child at a school and an after-school club has two devices. The entities of
a child at an institution are on its device, and the login's own on the login's. A child's
entities are known by the child's id in Aula, and a parent's calendar by the id of the parent's
profile at the institution, so they stay the same entities, with their entity ids and settings,
when Aula renames the child, the parent or the institution.
In the entity ids below, `<child>` is the child's first name and `<institution>` the
institution's name, as Aula has them; an installation set up before the children had devices
keeps the entity ids it had, such as `sensor.aula_presence_alma_school`.
Its list of homework is now each child's list of what is important: its word in the entity id
becomes `important` (`vigtigt` for one named in Danish), such as
`todo.aula_important_alma_school`, where no other entity has that id.

To leave a child at an institution out - one it no longer attends, or one you do not want in
Home Assistant - open **Settings > Devices & services > Aula Connect**, select the device, and
select **Disable**. A disabled device is not read from Aula at all: none of its entities, no
presence, calendars or picture, and the child at that institution is not in the websocket API or
the actions. **Enable** brings it back. A child Aula lists at a new institution gets its device and
entities by itself, at the next read. When Aula no longer lists a child at an institution, its
device is removed with its entities; a disabled one is kept until you delete it, which is
allowed once Aula no longer lists it.

### For each child

| Entity | State | Attributes |
|--------|-------|------------|
| `sensor.aula_<child>_<institution>_status` | The child's presence today, as the websocket API's `presence.state` names it: `upcoming`, `not_arrived`, `did_not_come`, `present`, `sleeping`, `field_trip`, `spare_time_activity`, `physical_placement` (present at a location), `gone`, `sick`, `absent`, `vacation`, `off` (a day the child does not attend) or `not_registered` (Aula does not register the child's presence); shown translated. Home Assistant's own unknown where it cannot be known; a status Aula has that Aula Connect does not know is unknown, and raises a notice under Repairs naming it. | `check_in_time`, `check_out_time`, `check_in_time_expected`, `check_out_time_expected`, `exit_with`, `institution_name`, `location_description`, `location_icon`, `location_name`, `main_group`, `date`, `phase`, `since` |
| `sensor.aula_<child>_<institution>_presence` | The phase of the child's presence today, as `presence.phase` names it: `expected`, `in_care`, `gone`, `not_coming` or `none`; shown translated. Home Assistant's own unknown where it cannot be known. | `check_in_time`, `check_out_time`, `check_in_time_expected`, `check_out_time_expected`, `exit_with`, `institution_name`, `main_group` |
| `sensor.aula_<child>_<institution>_present_duration` | Minutes from today's check-in to its check-out, or to now while the child is in care; unknown otherwise. | `check_in_time`, `check_out_time`, `main_group` |
| `calendar.aula_<child>_<institution>_events` | The institution's calendar: lessons with teachers and substitutes, events, holidays and booked meetings. | |
| `calendar.aula_<child>_<institution>_weekly_plans` | The weekly plan's tasks and comments, one all-day event each. | |
| `calendar.aula_<child>_<institution>_birthdays` | The birthdays Aula ties to the child, such as its class's, with the age each turns. | |
| `calendar.aula_<child>_<institution>_easyiq_weekly_plans` | The EasyIQ weekly plan. | |
| `calendar.aula_<child>_<institution>_newsletter` | The MinUddannelse newsletters, one for each week, with their HTML as the description. | |
| `image.aula_<child>_<institution>_picture` | The child's profile picture in Aula, read anew when it is shown, as Aula's link to it expires within the hour; the time it last changed. Aula's link is never an attribute. | `child_id` |
| `todo.aula_<child>_<institution>_important` | What the weekly plan marks as important - its tasks: homework, things to bring, things to decide - each due on its day: the number not ticked. Ticking one is remembered in Home Assistant only, never told to Aula; a task cannot be added, renamed or removed, as the plan is the teachers'. | |
| `binary_sensor.aula_<child>_<institution>_school_today` | On where today's kind is `school`: lessons are held, on a holiday too; off on a vacation, a closure, a weekend, a holiday without lessons and a day without lessons; unknown where the kind is not known. | `start`, `end` |
| `binary_sensor.aula_<child>_<institution>_school_tomorrow` | The same for tomorrow. | `start`, `end` |
| `sensor.aula_<child>_<institution>_school_start` | When the child's first held lesson today starts, where today's kind is `school`; unknown otherwise. | |
| `sensor.aula_<child>_<institution>_school_end` | When the child's last held lesson today ends, where today's kind is `school`; unknown otherwise. | |
| `binary_sensor.aula_<child>_<institution>_vacation_request` | On while the institution waits for an answer to a vacation request that can still be answered: `count` of them, null until the requests are read, and the first `deadline`. | `count`, `deadline` |

Every child entity shows the child's day today as the websocket API's `aula_connect/day/subscribe`
sends it, made by the same functions. `check_in_time` and `check_out_time` are today's own, never
another day's that Aula still tells; `check_in_time_expected` is the planned entry and
`check_out_time_expected` the time the child leaves by - the exit, or a child that decides itself
the end of its interval - none where Aula tells only its default time, which is no plan;
`exit_with` is who fetches the child, as the guardian wrote it. `date` is today, `phase` the
presence's phase and `since` the first day of a sickness or absence, or a vacation's start. The
presence entities are unavailable while Aula's daily overview cannot be read, and Home
Assistant's own unknown where a fact is not known.

The weekly plan and birthday calendars and the list of what is important come with an institution that has
weekly plans in Aula, the EasyIQ calendar with one that has EasyIQ's weekly plans, and the
newsletter calendar with one that has MinUddannelse's newsletters.

A school day is told from the lessons held in the institution's calendar, a cancelled lesson not
counted. A vacation with lessons is off. The day moves on at midnight in Denmark, whatever Home
Assistant's time zone.

### For each parent

| Entity | State | Attributes |
|--------|-------|------------|
| `calendar.aula_events_<parent>_<institution>` | The institution's calendar as the parent sees it, such as parents' meetings. | |

### For the login

| Entity | On when | Attributes |
|--------|---------|------------|
| `binary_sensor.aula_unread_message` | A message thread is unread, by its own read mark in Aula: `total` of them. | `total`, `subject`, `text`, `timestamp`, `recipients`, `sensitive`, `muted`, `marked` |
| `binary_sensor.aula_unread_post` | A post is unread: `total` posts. | `total`, `alert`, `title` |
| `binary_sensor.aula_unread_calendar` | Something in the calendar is unread: `total` items. | `total`, `alert`, `title`, `all_day`, `start_datetime`, `end_datetime` |
| `binary_sensor.aula_unread_gallery` | Something in the gallery or an album is unseen: `total` albums with something unseen, as Aula counts its gallery, and pictures outside one. | `total` |
| `binary_sensor.aula_unread_presence` | Something in Aula's presence module is unread, such as a vacation request: `total` items. | `total`, `alert`, `title`, `text`, `start_datetime`, `end_datetime` |
| `event.aula_calendar` | Fires for each item Aula notifies of in its calendar, such as an invitation. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |
| `event.aula_schedule` | The same, for the schedule. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |
| `event.aula_presence` | The same, for Aula's presence module, such as a vacation request. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |
| `event.aula_messages` | The same, for the messages; there only where reading the messages is shared. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |
| `event.aula_posts` | The same, for the posts; there only where reading the news is shared. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |
| `event.aula_pictures` | The same, for the gallery and the albums, the new pictures of one album at a read as one; there only where seeing the pictures is shared. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |
| `event.aula_documents` | The same, for the documents. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |
| `event.aula_administration` | The same, for what Aula tells a group's administrators. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |
| `event.aula_file_scanning` | The same, for files Aula's scan refused. | `event_type`, `config_entry_id`, `device_id`, `child_id`, `event_id`, `vacation_request_id`, `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id`, `document_id`, `subject`, `title` |

The attributes of the unread sensors describe the first unread item of those they count, one Aula also alerts of before the others. A
sensitive message shows no subject or text; read it in Aula.

Unread is what Aula's notifications say, and nothing else: an item is unread while Aula has a
badge of it, as Aula counts only badges; an alert alone, which can outlive its badge, is not. The
gallery and the albums are one. A
thread is the one exception: it is unread by its own read mark in Aula, which Aula's "mark as unread"
sets too.

The events are there only where "See what is unread" is shared. Each event type is one of Aula's own
kinds of notification in snake case, such as `invited_to_parental_meeting`,
`vacation_response_required`, `substitute_added`, `new_message_private_inbox` or `new_media`;
an automation picks the ones it wants by `event_type`. A kind Aula adds that Aula Connect does not
know yet fires as `unknown`. An event fires once for each item Aula
notifies of, never again for the same item, its badge and its alert as one, nor when a child's device is
disabled and enabled again; what Aula notified of while Home Assistant was down fires once Home
Assistant has started, as automations listen from then, and what was there when the login was
first set up never does. It tells
Aula's ids of what it is about, each empty where Aula names none: `config_entry_id` (the login),
`device_id` (the child's device, as the actions take it, where Aula names one of the login's
children), `child_id` (Aula's id of the child, where Aula says), `event_id`, `vacation_request_id`
(as `get_vacation_requests` gives it), `post_id`, `thread_id`, `album_id`, `media_ids`, `common_file_id` and
`document_id`. Of a message it tells only its thread's `subject`, never its text, and none of a
thread marked sensitive; of a post only its `title`. Home Assistant keeps an event's data in its
database. The ids of the notifications seen are kept in Home Assistant's storage, never their
text, and deleted with the entry. In a Home Assistant in Danish, the events are named in Danish,
such as `event.aula_kalender` and `event.aula_beskeder`.

## How the data is updated

Aula Connect asks Aula; Aula does not tell it when something changes. It asks as little as it
can, and lets Aula's notifications say when to ask for more.

- The notifications are read every 5 minutes.
- The threads and the vacation requests are read once an hour, and at once when the notifications
  of them change: a new one comes, or one goes as it was seen in Aula. While a websocket
  subscription listens to them, they are read once they are a quarter of an hour old, when it
  starts too.
- A child's presence is read by its institution's hours and its own day: every 5 minutes while it
  is expected to arrive or to leave, every 15 while it is there, every hour while it is sick, and
  not at all once it has gone home, or on a day off, until the institution opens again. A child
  still checked in while the institution is closed - after closing, at night, on a weekend or a
  closed day - is read every hour until it is checked out, as Aula checks it out by itself, late at
  night or early in the morning. It is not read at midnight: Aula keeps telling the day before
  until its status is reset, so a new day's first read is when its institution opens.
  What Aula tells is dated before it is kept: a check-in only with a status that says the child
  came, a check-out only once it has gone, and nothing on a day the child does not attend, such as
  a closed day or a weekend, as Aula then still tells the last day the child was registered. Each
  day's registration is remembered 60 days, so a past day keeps when the child came and went. A
  status 0 read at or after the close does not replace a record that says the child came or went.
  The hours, the closed days, the vacations and today's and tomorrow's plans are read once a day,
  and again an hour after a read fails; an institution that tells no hours in Aula is taken as
  open until 18. The minutes present count on in Home Assistant between reads.
- The way each child is reported sick is read once an hour, where someone may report sick.
- The calendars are looked at every 10 minutes. Events, weekly plans, EasyIQ plans and
  newsletters are read again every 2 hours, birthdays once a day, two weeks ahead.
- Looking further ahead or back in a calendar asks Aula for that period there and then.
- The news, the albums and the contact lists are read only while a websocket subscription
  listens to them, kept in memory for every subscriber alike, never on disk. The news is read when
  a subscription to it starts, and again only when a notification of a post comes while it is
  subscribed to: never at an interval, as reading it moves Aula's mark of when the news was last
  seen. The albums are read when a subscription to them starts and they are 45 minutes old, every
  45 minutes while they are subscribed to, as Aula's links to their pictures expire within the
  hour, and when a notification of a picture comes meanwhile. The albums sent are never older
  than 45 minutes. Where a post or an album
  appears and the notifications are over a minute old, the notifications are read first, so that
  it is unread or not as Aula has it. A contact list is forgotten a week after it was read, and
  when Aula Connect is reloaded.
- The albums' and the pictures' images are sent through the websocket API at Home Assistant's own
  addresses,
  each the same while Aula keeps the picture, and opened only by a user signed in to Home
  Assistant who may see the pictures: the address is signed for the user it is given to, for a
  week, and signed anew a day before. Home Assistant reads the picture from Aula when the address
  is opened, and keeps nothing of it; the browser keeps it a week, so that a picture seen once is
  not read from Aula again on that device. Where Aula's link is 40 minutes old, or Aula refuses
  it, it is read again first, once for every picture asking meanwhile. A video's `url` is Aula's
  own link; its `file` is one of Home Assistant's addresses too. Home Assistant signs its addresses anew when it starts, so a restart has each device
  read the pictures it opens once more. The actions answer with the same addresses, signed for
  the user calling, or for an automation with the rights shared with every user, and never with
  Aula's links: a video's `url` is null there.
- What is attached to a post or a message is sent the same way: its `file`, and for a picture or a
  video a smaller picture, its `preview`, at Home Assistant's own addresses, opened only by a user
  who may read the news or the messages. Home Assistant passes the file on from Aula as it is
  opened, a part of a video at a time, and keeps nothing of it. Where Aula's link is 40 minutes
  old, or Aula refuses it, the news or the thread is read again first, so that a file opens
  however long the page has been open. `format` says what it can be shown as; a page, or anything
  else that could hold a script, is only ever saved, never shown.
- The pictures Aula has of people are sent the same way: of the children and the guardians of a
  contact list (`picture`), of who wrote a message (`picture`), of a post's author
  (`author_picture`) and of who made an album (`creator_picture`), null where Aula has none. Each
  is opened only by a user who may read the place it was given in, and is saved under the person's
  name. The browser is told to keep nothing of a contact list's, as other families' details are never on
  disk; Home Assistant forgets the links to them with the list.
- A child's planned coming and going, who may fetch it, and what keeps a day from being planned -
  the institution's hours and closed days, the child's vacations - are read only while a
  websocket subscription listens to them, when it starts and they are a quarter of an hour old,
  and once a quarter of an hour while it listens; kept in memory for every subscriber alike, never
  on disk nor in the diagnostics.
- What is unread is counted from the notifications alone: no list is read to count it.
- `aula_connect/notification/list` reads each event a kind's unread items are about alone from
  Aula, once for each; the rest it tells from the notifications and from what is read already.
  It never reads a post alone.
- Updating any of the entities (`homeassistant.update_entity`) reads everything now. A change
  made in Aula through Aula Connect - a sick report, a post or an album seen, a thread read, a
  reply, a plan, a vacation, a name to fetch a child, an invitation answered, a meeting's time -
  reads again only what it touched, after it has answered: the presence, the notifications, the
  threads, the vacation requests, the plans subscribed to, or the calendar's events, and the
  event the unread items hold is read anew when they are next asked for. `aula_connect/refresh`
  reads one kind of it again now, by Home Assistant's debouncer; the subscriptions send what it
  changed.

A single read that fails does not change anything: Aula Connect waits 10 seconds and reads that
part once more - the login, presence, messages, notifications, or one kind of calendar, such as
the birthdays. Only when that fails too do the entities that show it become unavailable, and the
others stay as they are; the same holds for a child Aula gives no presence for. The log says once
that Aula could be read only in part, and once that it can be read in full again; the
unavailable entities show it for as long as it lasts.

## Examples

A notification when a child has gone home - checked out, or gone from its institution:

```yaml
automation:
  - alias: "Alma has gone home"
    triggers:
      - trigger: state
        entity_id: sensor.aula_alma_school_status
        to: "gone"
    actions:
      - action: notify.notify
        data:
          message: "Alma has gone home ({{ state_attr('sensor.aula_alma_school_status', 'exit_with') }})."
```

A notification when a message arrives in Aula:

```yaml
automation:
  - alias: "New message in Aula"
    triggers:
      - trigger: state
        entity_id: binary_sensor.aula_unread_message
        to: "on"
    actions:
      - action: notify.notify
        data:
          title: "Aula"
          message: "{{ state_attr('binary_sensor.aula_unread_message', 'subject') }}"
```

Tomorrow's weekly plan, read in a script:

```yaml
script:
  tomorrows_plan:
    sequence:
      - action: calendar.get_events
        target:
          entity_id: calendar.aula_alma_school_weekly_plans
        data:
          start_date_time: "{{ (today_at() + timedelta(days=1)).isoformat() }}"
          duration:
            days: 1
        response_variable: plan
      - action: notify.notify
        data:
          message: >-
            {{ plan['calendar.aula_alma_school_weekly_plans'].events
               | map(attribute='summary') | join('\n') }}
```

The calendars show in Home Assistant's own calendar, as every calendar entity does.

## Changing and logging in again

- When Aula no longer accepts the login, as happens when it has not been used for a long time,
  Home Assistant says the login has expired. Select **Reconfigure** on the notice and approve
  with MitID again; the entities stay as they are.
- To log in again before that, select **Reconfigure** on the integration's entry. A login stays
  the MitID account it was set up with: another MitID account is refused there, and is added as
  a login of its own.

## Known limitations

- Aula has no public API. Aula Connect reads what aula.dk shows, and can stop working when Aula
  changes; report it under [issues](https://github.com/HairingX/ha_aula_connect/issues).
- The login is approved only by scanning a QR code with the MitID app. MitID code displays,
  code readers and approving in the app on the phone that shows the page are not supported.
- The texts Aula Connect adds to calendar events, such as the word for a substitute teacher and the
  one for the age a child turns, are in Danish.
- A value Aula sends that Aula Connect does not know, such as a new presence status, is shown and
  sent as unknown until an update of Aula Connect knows it.
- What is sent to Aula is limited to the actions below. A new message cannot be started, only a
  reply in a thread there is; pick-up times, check-in and check-out cannot be registered.
- A child reported sick through IST's Tabulex cannot be reported well again from Home
  Assistant: Tabulex takes no report back. It is found in Tabulex by its whole name, else its
  first name, and only at the institution Aula has it at; elsewhere it is not reported.
- Whether the family wrote to the teachers yesterday is known only of replies sent through Home
  Assistant, and a school day there is any weekday.
- Photos are not in Home Assistant's media browser yet.
- A subject is matched by the Danish school subjects' names and abbreviations Aula Connect knows;
  names a client gives subjects of its own are not known to it.

## Changing things in Aula

> **None of these has been tried against the real Aula yet.** They are built from what Aula's own
> web portal sends, and tested against a simulated Aula. Try each once, on a date you choose -
> for example a vacation far ahead that you then delete - before relying on it.

Aula Connect changes something in Aula only where its [options](#options) give whoever asks the
right to that kind of change, and only when they ask for it: an action called by hand,
by a script or an automation, or a command a client sends through the websocket API on a user's
explicit action. The one exception is the pictures: as in Aula, a picture a client opens is
marked seen (`aula_connect/media/mark_seen`), and an album opened has its own notifications - that it was shared, or had pictures added -
deleted (`aula_connect/album/mark_opened`), with the right to mark pictures seen. These two only
delete notifications: they take no `request_key`, are sent once, answer `notifications_deleted`,
how many went, and are neither listed nor read back; where Aula cannot be reached or does not
confirm them, they answer `home_assistant_error` with the key `cannot_connect`. Nothing is sent by the regular reads. Each is sent once and never again by itself.
A change refused before or as it was sent - Aula could not be reached, or refused it - was not
done, the error says so (`not_sent`), and nothing is read back. Only a change that went out
without a good answer is read back, as Aula may have done it all the same: where it would show is
read at once; found done, it answers as done, with `after_error` true in the websocket answer,
and in the action's response where it has one; found not done, the error says so (`not_done`),
and it can be sent again; where that cannot be read, the error says Aula is not answering, so it
cannot be seen whether it went through (`outcome_unknown`, with the change's id as the placeholder
`unsettled_id`). Then `aula_connect/unsettled/check`, and the action `aula_connect.check_change`, read it
again later by that id, sending nothing, and what a change found done
touched is read again in the background, as after a change Aula answered well; a reply,
notifications cleared and an album's pictures marked seen are held to what was read before they
were sent, kept with the change while it is listed unsettled, so without it they answer
`unknown`. A check only reads, so what would now keep a change from being sent - a day passed,
given a vacation or closed since, the guardian's custody, a request, a thread, an event or a name
gone, a time no longer booked - never keeps it from being read back: it answers what Aula shows,
and `unknown` where what it would be held to is gone.

Every error is translated, in English and Danish, with a key telling why. A change Aula's rules
refuse before anything is sent - a day that cannot be planned, a deadline passed, a reply too
long - is `service_validation_error`, as an action raises it, with the placeholders its key
declares: a plan lacking a field (`plan_field_missing`, naming the `field`), times out of order
(`plan_times_order`) or outside the day's hours (`plan_outside_hours`, naming the `field` and the
`date`), a repeat ending before the day or more than a year after today (`plan_repeat_end`), a name to
fetch too short or too long once stripped (`pickup_name_length`), a child to go home with that is
not listed (`plan_go_home_with_unknown`), a vacation's days that cannot be registered
(`vacation_period`, with its `reason`), a vacation request's day left unanswered, without its
times or not to be answered (`vacation_request_day_unanswered`, `vacation_request_times_missing`,
`vacation_request_day_locked`), and an invitation answered for a whole series that is answered by
occurrence, with no one coming or more than there is room for (`event_answer_scope_missing`,
`event_participants_none`, `event_participants_too_many`, with the `room` left). Every check a
client would otherwise make of these is made here, so that each client says the same; a field of the wrong kind, such as an
id that is no positive whole number, a text too long or too many children, is refused by the
schema the command and its action share, `invalid_format` on the websocket;
a right the login's options do not give the user is `not_allowed` with the key `right_missing`,
naming the right; an entry, child or item not there is `not_found`; and Aula not reachable or
not readable is `home_assistant_error`.

Aula Connect keeps every change sent to Aula that is not yet settled, so that a reload or
another client knows of a change that may have gone, and none is sent twice. A change is
listed from the moment it is sent - `sending` while it is out, `unknown` once it went out without
telling whether it was done, `checking` while a check reads it back - until Aula's answer or a
read back tells it done or not done, or Aula refused it. A change Aula answered well, or refused,
leaves the list at once, what it was answered as kept for a request it held back; one a read back
settled stays a minute more, `done` or `not_done`, so that every subscriber is told the outcome, then goes. There is one list for every login, kept in Home
Assistant's storage across a restart and a reload, a change out when Home Assistant stopped being
`unknown` after it; a change is written to it before it is sent, and one that cannot be written is
not sent (`not_written`). A change of a login's own goes with that login when it is removed; a
change of the children stays listed while any login, loaded or not, has one of its children, and
goes with the last; removing the last login removes the list. A change kept from before of
children no login has any more is listed no more when Home Assistant starts. A sick report, and a
day or series planned, leave the list once their days are over by Home Assistant's time zone, and
any change unsettled for 7 days is no longer kept, which the log says, naming the kind of change
alone.

Every change is declared either a change of the children's in Aula - their presence, their
vacations, their time in a meeting - or one of the login's own. Its children are read when it is
made ready and kept with it for good: a vacation or a name deleted is a change of the children
Aula registers the vacation or saves the name for, but a child whose device is disabled in every
login, which is left out; a vacation registered for none of the children the login itself shows is
refused, nothing sent (`vacation_not_found`), as every change is asked for those. Two changes are the same where they do the same in Aula, though sent apart: a
change of the children's through any login, one of the login's own through that login alone; a
thread's page and who sent it never count, and a text counts trimmed:

| Change | The same where it has the same | Its children | Through |
|--------|--------------------------------|--------------|---------|
| `sick/report`, `sick/undo` | command, child and day | the child | any login |
| `vacation/create` | children, first day, the day after the last, and comment | the children | any login |
| `vacation/delete` | vacation | those the vacation is registered for, as read when it was made ready | any login |
| `vacation_request/answer` | request, child and answer: the days and the comment | the child | any login |
| `plan/save` | child, day and every field of the plan: the way home (`exit_type`), `entry`, `exit`, `exit_with`, `self_decider_start` and `self_decider_end`, the comment, the spare time, `repeat` and `repeat_end` | the child | any login |
| `plan/repeat/delete` | child, plan and day | the child | any login |
| `pickup/create` | children and name, its spacing aside | the children | any login |
| `pickup/delete` | name | the child the name is saved for, as read when it was made ready | any login |
| `meeting/book`, `meeting/move` | command, event, child, slot and the time's index | the child | any login |
| `meeting/decline` | event and child, with or without the time booked | the child | any login |
| `thread/reply` | thread and text: a reply is the same about a child or not | none | the same login |
| `thread/mark_read`, `thread/mark_unread` | command and thread | none | the same login |
| `notification/clear` | kind, or none for every part | none | the same login |
| `post/mark_seen`, `album/mark_seen` | command, and the post or the album | none | the same login |
| `event/answer` | event, occurrence, answer (`accepted` or `declined`), and how many adults and children come (`adult_count`, `child_count`): the guardian's own | none | the same login |

While a change is listed and not settled, a change that is the same, or that clashes with it, is
refused, nothing sent (`unsettled`, with the listed change's id as the placeholder `unsettled_id`,
and `same`, `true` where it is the same), whoever sends it and from where; Aula Connect decides
this in the same step as it writes the change down, so two calls from two clients cannot both go.
Two changes clash where each touches the same thing in Aula, on days that overlap; what each
touches is worked out when it is made ready:

| Change | Touches |
|--------|---------|
| `sick/report`, `sick/undo` | the child's sickness, on the day |
| `vacation/create`, `vacation/delete` | each child's vacations, from the first day to the last |
| `vacation_request/answer` | the request, for the child |
| `event/answer` | the guardian's answer to the event through the login, for the occurrence, or every occurrence |
| `meeting/book`, `meeting/move`, `meeting/decline` | the child's time in the meeting |
| `thread/reply` | the reply in the thread through the login, by its text on one line, and the thread's read mark |
| `thread/mark_read`, `thread/mark_unread` | the thread's read mark through the login |
| `post/mark_seen`, `album/mark_seen` | the post or the album through the login |
| `notification/clear` | the login's notifications of that part of Aula, or every part; Aula's overview is both `posts` and `file_scanning` |
| `plan/save`, `plan/repeat/delete` | the child's plans: the day, or the series from it, as read from Aula before it is sent; two series clash where they share a day, and any two changes of one plan. A plan saved as fetched by a name (`picked_up_by`) also relies on that name among those who fetch the child, so it clashes with that name added or deleted, though not with another plan naming it |
| `pickup/create`, `pickup/delete` | the names who fetch the child through the login, by the name, its spacing and case aside |

The lock is held per child: a child a read back found done or not done no longer holds back a
change, though another child of the same change is still unknown. A change of the login's own
holds back until it is found.

A sick report and taking one back are read back on their day alone, as Aula tells only today's
presence. What is packed is no change in Aula, and is never listed.

`aula_connect/unsettled/subscribe`, with no entry, sends `{"changes": [...]}`, the changes the user
subscribing is shown, at once and each time what they are shown changes - the list, a child's
device enabled or disabled, a login set up, unloaded or its options changed, a person changed -
never the same twice; it is not ended by an entry's unload, and a change of a login not loaded is
shown as it is kept. A change is shown to a user where it could hold back a change of theirs:
through the login it went through, for a change of the login's own, or through any login with an
enabled device of one of its children, where the user has the right of that change or of a change
that clashes with it. Each change has `id`, Aula Connect's own, `command`, without
`aula_connect/`, `groups`, the groups of changes it belongs to, as `change_groups` in
`aula_connect/info` names them - two changes clash where their groups meet - `entry_id`, the login it went through, `status` (`sending`, `unknown`,
`checking`, `done` or `not_done`), `sent`, when (ISO, UTC), `about`, what it is about, every
key sent and null where it does not apply - `start` and `end`, its first day and the day after its
last, `end` null for no end, for a change of a child's plans `repeat` (`never`, `weekly`,
`every_2_weeks`), how its days repeat from `start`, and `event_id`, `occurrence`, `thread_id`,
`post_id`, `album_id`, `vacation_request_id` and `kind` - `fingerprint`, equal for two
changes that do the same, `child_ids`, those of its children the user is shown it for, none for a
change of the login's own, `found`, what a read back found for each of those so far, each
`child_id` with its `status`, `done` or `not_done`, `title` (a thread's subject, a vacation request's title, where
making it ready read one), `comment` and `text`. A thread's subject and a reply's text are told
only to a user who reads the messages through the login it went through, and a comment only where
every child of the change is one the user is shown it for; otherwise they are null and named in
`untold`. Who sent it is not told.

`aula_connect/unsettled/check` with `unsettled_id`, and the action `aula_connect.check_change` with the same,
read back that listed change where it is shown to the user (`not_found` otherwise), and send
nothing. Aula Connect reads each child's part through a loaded login that has the child, the one
the change went through first, whatever rights the user has through it - the child is the same
child in Aula for every guardian - and keeps what it finds; a part no loaded login can read stays
unknown. It answers `result`: `done` where every child counted was found done, `not_done` where
any was not, `sending` for a change still out, which it does not read, and `unknown` otherwise;
and `found`, what was found for the user's own children. Checks of one change at the same time
read it once. A change whose every child, or for a login's own the one read, has been found is
settled. A change or a check whose login is unloaded while it is made ready is `not_found`, and
nothing is sent or listed; a change Aula answered is told as Aula answered it though its login was
unloaded meanwhile; one that went out without a good answer after its login was unloaded is
`unknown`, unread, and stays listed.

Every change listed - every change sent to Aula from the websocket API but
`aula_connect/album/mark_opened` and `aula_connect/media/mark_seen`, which are not - carries
`request_key`, a key of the user's call that sent it, 1 to 64 characters, new for each call; one
without it is `invalid_format`, and the actions send none. Aula Connect notes it the moment the change arrives, bound to the command and its
arguments, by the user and the key, and keeps what became of it 24 hours, in its storage. A change
sent again with a `request_key` already answered is answered as before - done, refused or failed
alike - never sent again, so a retry meant to send it anew takes a new key; arguments are the same
where they are once every field null or at its default is left out, at any depth. One sent
again with other arguments or as another command is refused (`request_conflict`), and one sent
again while the first is made ready is refused (`in_progress`). `aula_connect/request/get` with `request_key` and `age` answers,
reading nothing and only for the user who sent it, every field sent and null where the status has
none: `{"status": "preparing"}` while it is made
ready; `{"status": "not_sent"}` where nothing is kept of it, so nothing was sent; `{"status":
"forgotten"}` where nothing is kept of it and `age`, the seconds since the call as its client
counts them, is more than the 24 hours an outcome is kept, so that what became of it cannot be
told; `{"status":
"done", "result": ...}`, its answer; `{"status": "failed", "error": ...}`, its error's `code`,
`message`, `translation_key`, `translation_domain` and `translation_placeholders`; or `{"status": "unsettled",
"unsettled_id": ..., "same": ..., "change": ...}`, the listed change it is or that held it back,
with that change's status, or what it was settled as, null where neither is kept any more.

What a change done remembers of the family -
a sick day, the thread written in - is remembered by the login as it is when Aula answers: by the
login reloaded, and by none where it was removed. What it touched is read again only while the
login is loaded. It is done as the guardian whose MitID the entry logged in with. A user calls them with their own
rights - the owner's where the login is theirs, the shared ones otherwise - and so does a script or
an assistant, with the rights of the user who starts it or speaks to it; an automation has the
shared ones.

| Action | What it does in Aula |
|--------|----------------------|
| `aula_connect.report_sick` | Reports the child sick today at the institution Aula has it at, the way that institution lets guardians: in Aula's presence module, or through IST's Tabulex where its Aula widget is how the institution takes sick reports. Responds with the way it was reported. |
| `aula_connect.undo_sick` | Takes back today's sick report. |
| `aula_connect.check_sick_report` | Sends nothing: tells what `report_sick` would do - the `route`, and `sick_report`: whether the child is reported sick today, whether it can be reported or the report taken back now, and why not (`no_route`, `no_custody`, `already_reported`, or in Tabulex, looked up by its name, `child_not_found` or `other_institution`). Through Aula the daily overview is read first. It takes the right to report sick. |
| `aula_connect.add_vacation` | Registers a vacation or time off, whole days from `start` to the day before `end`: the start today or later, the end after it and at most a year and a day after it, a comment of at most 250 characters; else it is refused before anything is sent (`vacation_period`). |
| `aula_connect.delete_vacation` | Deletes a vacation registered for one of the children, where Aula lets it be changed. |
| `aula_connect.answer_vacation_request` | Answers the institution's vacation request `vacation_request_id`: for each weekday after today, whether the child comes, with `entry` and `exit` times where the request asks for them, the entry first and within the day's hours, and a `comment` of at most 1000 characters. Every weekday that can be answered is answered, and none that cannot - today or past, a closed day, a deadline passed - or it is refused before anything is sent. |
| `aula_connect.reply_to_thread` | Replies in the thread `thread_id`, to everyone in it, as plain text, and marks it read to the reply; with `device_id`, the thread is remembered for that child. Nothing is sent without a thread. Responds with `read`, whether the thread was marked read. |
| `aula_connect.mark_thread_read` | Tells Aula the thread `thread_id` was read. Responds with `changed`, whether it was sent. |
| `aula_connect.mark_thread_unread` | Tells Aula the thread `thread_id` was not read, as Aula's "Mark as unread" does. Responds with `changed`, whether it was sent. |
| `aula_connect.mark_album_seen` | Tells Aula every unseen picture of the album `album_id` has been seen. Responds with `notifications_deleted`, how many of Aula's notifications went. |
| `aula_connect.mark_post_seen` | Tells Aula the post `post_id` has been seen: Aula's notifications of it are deleted, as opening it in Aula does, and it is no longer unread. Where Aula has none, nothing is sent. Responds with `notifications_deleted`, how many of Aula's notifications of it went. |
| `aula_connect.save_plan` | Plans in Aula's presence module when the child comes (`entry`) and goes (`exit`) on `date`, and how it goes home (`exit_type`: `picked_up_by` with who fetches it in `exit_with`, at most 200 characters, a guardian by their name alone, `self_decider` with `self_decider_start` and `self_decider_end`, `send_home`, or `go_home_with` with the child as `get_go_home_with` names it, "name (group)"), with a `comment` of at most 250 characters and a `spare_time` activity where the child has one; `repeat` `weekly` or `every_2_weeks` saves it from that day on, until the day before `repeat_end` or with no end, overwriting the plans it overlaps. Where the day's plan is a day of a series, `scope` is `day`, the day alone, saved as Aula's portal saves it, or `series`, the series from it. A day passed, a weekend, a day more than a year ahead, a closed day, a day on vacation, a field the plan lacks, times out of order, and a time the guardian may set outside the institution's general or specific hours that day, both included, are refused before anything is sent; what the institution does not offer, and the times the way home does not take, are left out. A name to fetch the child that is neither a guardian nor a name saved for it is saved first, under the same change; a child to go home with not in `get_go_home_with`'s list is refused. |
| `aula_connect.delete_plan_repeat` | Ends the repeating plan `plan_id` the day before `date`, as Aula's "delete the repetition" does. A plan that does not repeat is never deleted, only changed. |
| `aula_connect.add_pickup` | Saves `name`, 2 to 100 characters once the spaces around it are taken off, as one who may fetch the children whose devices `device_id` lists; a name of a guardian or a name saved already for each of them is done without sending anything. |
| `aula_connect.delete_pickup` | Deletes the name `pickup_id` saved as one who may fetch a child; the people Aula relates to the child, such as its parents, are never deleted. |
| `aula_connect.answer_event` | Answers the guardian's invitation to the event `event_id`: `answer` `accepted` or `declined`, with how many adults and children come, `adult_count` and `child_count` (0 to 20 each), where the invitation asks, and at least one when accepting, no more than there is room for. For a repeating event, `occurrence` answers the occurrence on that day alone, the day `get_event` tells as `series.occurrence`; without it, the whole series, where Aula lets it be answered at once. A meeting is booked, not answered; an event past its deadline, or one the guardian is not invited to, is refused before anything is sent. |
| `aula_connect.book_meeting_time` | Books the time `index` of the slot `slot_id` of the meeting `event_id` for the child, as `get_event` with the child's `device_id` lists them in `meeting.times`. A time with no room left is refused before anything is sent; one taken meanwhile is refused by Aula, and the error says to choose another. |
| `aula_connect.move_meeting_time` | Moves the child's time booked in the meeting `event_id` to the time `index` of the slot `slot_id`, as `book_meeting_time` books it. |
| `aula_connect.decline_meeting` | Declines the meeting `event_id` for the child, as Aula's "decline the meeting for my child" does: for every guardian of the child, after which no time can be booked for it. With `slot_id` and `index`, they must name the time booked for the child, or nothing is sent. |
| `aula_connect.check_change` | Sends nothing: reads back whether a change was done, after it answered `outcome_unknown`, as `aula_connect/unsettled/check` does. `unsettled_id` is the change's id, which the `outcome_unknown` error gives as its placeholder `unsettled_id`; the change must be one shown to the user. Responds with `result` - `done`, `not_done`, `sending` for a change still out, or `unknown` where that cannot be read - and `found`, what was found for each of the user's children of the change, each `child_id` with its `status`. |
| `aula_connect.clear_notifications` | Clears the guardian's notifications of the part of Aula `kind` is in, or of every part without one, as Aula's "clear notifications from" does: `calendar`, `presence`, `messages`, `documents`, `posts` with `file_scanning` (Aula's overview), or `pictures` (Aula's gallery, the notifications of new pictures in an album included). Without `kind`, only the parts with something unread are cleared, and nothing is sent where none has. Clearing the messages clears their notifications, but a thread marked unread in Aula stays unread. Afterwards it cannot be seen what was unread there. Responds with `cleared`, a list of each `kind` it cleared unread items of with their `count`, and `threads_unread`, how many threads stay unread by their own read mark, null unless the messages were cleared. It takes the right to clear notifications. |

An action about a child names it by `device_id`, the child's device: chosen from the devices in
the action's form, or in YAML its id, which the template `device_id()` gives from any of the
child's entities. One for several children takes a list of their devices, all of one login. An
action about the login, such as one naming a vacation, a thread or a post by its id, takes
`config_entry_id`, the entry of the guardian it is done as. A device that is no child of Aula
Connect, or that is disabled, is refused, and so is a child of another login than the one named.
Each change responds, where asked, as its websocket command answers, with `after_error` true
where Aula answered with an error but the change was found done; called without asking, it is
done all the same. Where the
institution takes sick reports in IST's Tabulex, `report_sick` reports the child sick there, for
today, through the login's widget into Tabulex, and it cannot be taken back; `undo_sick` says so.
Where it takes them not from guardians at all, `report_sick` says so and sends nothing. Each
responds with the route it took: `aula` or `tabulex`.

```yaml
action: aula_connect.report_sick
data:
  device_id: "{{ device_id('image.aula_alma_school_picture') }}"
```

```yaml
action: aula_connect.add_vacation
data:
  device_id: ["{{ device_id('image.aula_alma_school_picture') }}"]
  start: "2027-07-05"
  end: "2027-07-24"
  comment: Sommerferie
```

What a sick report needs to remember - the days each child was sick, as reported through Home
Assistant or seen in the presence, the thread the family last wrote to the
teachers in, and the days it wrote - is kept in Home Assistant's storage for 60 days, and
deleted with the entry. So is what is important ticked done and what was ticked packed each day, and what each day of a child's coming and
going read from Aula was planned with - the times and the name who fetched it - from which the
websocket API tells the times and names used most, and when each child came and went each day,
as Aula told it that day, so that it can be told for the days gone by.

## Reading Aula in automations

Everything the websocket API sends, an automation or a script reads with an action that responds, as
`calendar.get_events` does, but the contact lists, which no action reads, as Home Assistant keeps
what an action responds with in a trace on disk. A user calls them with their own rights, a script or an assistant
with those of the user who starts it or speaks to it, and an automation with the shared ones;
what is unread is told only to whom may see it. Each takes `config_entry_id`, or, about a child,
the child's `device_id`, as the actions that change Aula do.

| Action | Responds with |
|--------|---------------|
| `aula_connect.get_event` | `event`, what Aula tells of one event or invitation alone, read now by `event_id` (as the event entities tell it): its title, times, description, place, organisers, the groups invited, how many were invited and answered (`invited_count`, `answered_count`), the guardian's answer and the `deadline`, the attachments counted (`attachment_count`), and `children`, those of the login's children Aula lists as invited, each `child_id` with the time booked for it - empty where Aula lists none. With a child's `device_id`, `booked` is that child's time. It tells too whether the guardian may answer it (`can_answer`) and with what (`answer_options`), whether they answered (`answered`), whether it waits for their answer (`awaits_answer`) and is past its deadline meanwhile (`overdue`), how many may come and have said they come where it asks (`participants`, with `max_answer`, the most the guardian may answer that come), whether each child invited still needs a meeting's time (`needs_booking`), the occurrence read of a repeating event and whether the series may be answered at once (`series`), and a meeting's times, each as it concerns that child (`meeting`). With `occurrence`, a day, it reads that occurrence of a repeating event. Any user. |
| `aula_connect.get_posts` | The newest 20 posts of the news, as `aula_connect/post/subscribe` sends them, but that an attachment's `url` and `thumbnail` are null, as Aula's links are never in an action's response; its `file` and `preview` are at Home Assistant's own addresses, as for `get_albums`. They are read when no subscription listens to the news, as a subscription would read them. Takes the right to read the news. |
| `aula_connect.get_post` | One post by `post_id`, read alone from Aula, its attachments as for `get_posts`. **Reading a post alone may tell Aula the post was read**; nothing in Aula Connect reads one but this action. Takes the right to read the news. |
| `aula_connect.get_albums` | The newest 20 albums, as `aula_connect/album/subscribe` sends them; read again once 45 minutes old. The pictures are at Home Assistant's own addresses, for the user calling, or for an automation with the rights shared with every user. Takes the right to see the pictures. |
| `aula_connect.get_album` | An album, `media_count`, how many pictures and videos it has, and the `page` of 12 of them, from 0, the newest first, as Aula's web app reads them, with `more`, whether a page follows. The pictures are at Home Assistant's own addresses, as for `get_albums`; a video's `url` is null, as Aula's link to it is never in an action's response, and its `file` is at such an address too. Takes the right to see the pictures. |
| `aula_connect.get_media` | One picture or video by `media_id` (one of the `media_ids` an event tells), read alone from Aula, at Home Assistant's own addresses as for `get_album`. Takes the right to see the pictures. |
| `aula_connect.get_threads` | The newest threads as last read, as `aula_connect/thread/subscribe` sends them, and `more`, whether Aula has more further back; with `page` (from 0, the newest), that page of the threads, read from Aula when called. A sensitive one without its text. Takes the right to read the messages. With a child's `device_id`, the threads about the child that can be replied in, and the one remembered for it, as `aula_connect/child/thread/list` answers, `thread_ids` found further back too; that takes the right to reply instead, and no `page`. |
| `aula_connect.get_thread` | A thread's newest messages by `thread_id`, also of a thread further back than the newest; with the `page` of `get_threads` it was listed on, it is looked for there first, however far back. A sensitive thread is never read. Its attachments are told as for `get_posts`. Takes the right to read the messages. |
| `aula_connect.get_days` | The facts of each of the child's days from `start` to the day before `end`, at most 21 days, weekends included, as `aula_connect/day/subscribe` sends them: the kind of day, whether the child attends, whether its school holds lessons though it may not attend, the institution's hours or closure, a holiday, a vacation, the lessons, the plan, the presence, whether a message about the child was written and the run of days off each date is in. The weeks' plans, hours and vacations are read where older than a quarter of an hour, and the calendar of the days; what cannot be read is null. Any user. |
| `aula_connect.get_child` | The child as `aula_connect/child/subscribe` sends it: its login, picture and rights, and whether Aula registers its presence, how it is reported sick and whether it can be now, the vacation requests waiting for an answer and whether it has a timetable. Any user. |
| `aula_connect.get_opening_hours` | The child's institution's closed days, each from `start` to the day before `end`, and the institution on each day from `start` to the day before `end`, at most 62 days: whether it is open, its hours and what closes it. Any user. |
| `aula_connect.get_vacations` | The child's vacations, in order of their start: those registered, and each run of a vacation request's days answered not coming. Any user. |
| `aula_connect.get_vacation_requests` | `vacation_requests`, the child's vacation requests, each from `start` to the day before `end`, whether the guardian may answer it (`can_answer`), every weekday with the answer Aula has, why it cannot be answered (`locked`: `today_or_past`, `closed` or `deadline`) and the times an answer is held to (`bounds`). Any user. |
| `aula_connect.get_notifications` | What Aula's notifications leave unread, by kind, each item with its `event_type` and Aula's ids of what it is about, from the notifications last read; of the messages, the threads unread by their own read mark; and `counts`, how many are unread of each kind: the posts once per post, the pictures by the pictures unseen, every other kind per item. Takes the right to see what is unread. |
| `aula_connect.get_plans` | The child's days from `start` to the day before `end`, at most 21 days, each with its plan in Aula's presence module, why it cannot be planned (`past`, `weekend`, `too_far`, `closed`, `vacation`, `no_custody`, or `unsupported` for a plan whose way home or repeat Aula Connect does not know) and the hours a plan is held to (`bounds`), the listed changes of its times that cover it (`listed`), the ways the child may go home, the times the guardian may set, whether they have custody of it, who may fetch it: the people Aula relates to it and the names saved, each with the `id` it is deleted by, and the times and names used most (`often`), each `value` with how often (`count`) and when it was last used (`last_used`). Read where older than a quarter of an hour. Any user. |
| `aula_connect.get_plan_overlap` | The period of the child's plans saved before that a plan from `date`, repeating by `repeat` until the day before `repeat_end`, would overwrite, from its `start` to the day before its `end`, as Aula tells it; none for a plan that does not repeat. Takes the right to plan coming and going. |
| `aula_connect.get_go_home_with` | The children the child may go home with, as Aula lists them to choose from, each with its group; read now and kept nowhere. Takes the right to plan coming and going. |
| `aula_connect.get_packing` | What the child brings on `date` - [the things to bring](#things-to-bring) for the subjects on its timetable that day, with the changes applied - and the changes that can apply that day. Any user. |

```yaml
actions:
  - action: aula_connect.get_event
    data:
      config_entry_id: "{{ trigger.to_state.attributes.config_entry_id }}"
      event_id: "{{ trigger.to_state.attributes.event_id }}"
    response_variable: invitation
  - action: notify.notify
    data:
      message: "{{ invitation.event.title }}, answer by {{ invitation.event.deadline }}"
```

What an action responds with is the user's: Home Assistant keeps it in an automation's or a
script's trace.

## Things to bring

The family's standard of what to bring is a list of rules, each naming where it applies - a
thing, what it holds (`where` of kind `thing`, with the thing's name); a subject on the timetable
(`subject`, with its name); or the day itself (`day`, with no name) - the things brought there,
and the children it is for: every child, only those chosen, or every child but them. A gym bag
may hold a towel for one child and indoor shoes for another. A thing is known by its name,
whatever its capitals, and has an icon (`mdi:...`) or none, the same wherever it is brought.

The standard and its changes are kept in Home Assistant's storage, private to the login, and
deleted with it; nothing of them is sent to Aula. The standard is changed through Aula Connect's
websocket API, or the action `update_pack_standard`, a change at a time for each child chosen: a thing added, removed or put in place
of another, where the child brings it, takes the child out of the rules there and puts it in the
rule bringing just what it then brings, or in one of its own. The changes kept are left as they
are, so that one until further notice still applies after the standard is changed. Changing the
standard, and setting a thing's icon wherever it is brought, take the right "Change what is to
be packed".

A login set up before the standard was kept this way has it moved from its options into its
storage once, with the icon each change gave the thing it brought; a thing's text is no longer
kept, and a thing the options named in no rule of what to bring, nor in what a thing holds, is
not moved.

A child brings, on a day, the things of the rules for each subject on its timetable that day, in
the order of the lessons, but a lesson whose status says it is cancelled, and then the day's own
things. A subject is matched by
its name or its abbreviation, with or without the class, so that a rule for `Idræt` (PE) applies
to the lessons `IDR` and `3.B IDR` alike, for the Danish school subjects Aula Connect knows. Each
thing is brought once, with what it holds for the child, one level deep; a thing that holds
itself, however deep, is left out of what it holds.

### Changing what is packed

A change puts one thing in place of another, adds one, or removes one, for some children, from a
day to another or until further notice. It changes what a thing holds (`where` of kind `thing`,
with the thing's name), what a subject brings (`subject`, with its name), or the day itself
(`day`, with no name): the day's own additions are brought on a day with lessons, or on the one
day a change is made for. A change is made against the standard, never against another change.

Of the changes of the same thing in the same place for a child on a day, the one starting last
applies, and of two starting the same day the one made last; a change for some days within one
until further notice applies on its own days alone, and the one until further notice again after
them. A change until further notice ends the day before a later one of the same thing in the same
place starts for the child; that day is told as `until`. A thing of a subject is decided by the
later of the subject's change and the day's.

The changes are kept in Home Assistant's storage, private to the login, until 14 days after the
last day they can apply, and deleted with the entry; nothing of them is sent to Aula. Making or
deleting one takes the right "Change what is to be packed", on by default for everyone.

| Action | What it does |
|--------|--------------|
| `aula_connect.add_pack_change` | Keeps `changes`, 1 to 50, for the children whose devices `device_id` lists, from `start` to the day before `end`, or until further notice without `end`, all or none. Each has `kind`, `replace`, `add` or `remove`; `where`, `{"kind": "thing", "name": ...}`, `{"kind": "subject", "name": ...}` or `{"kind": "day"}`; `thing`, the thing to bring, for `replace` and `add`; `replaces`, the thing taken away, for `replace` and `remove`; and `icon`, an `mdi:` icon a thing typed is given wherever it is brought; each text at most 200 characters, an icon at most 100. Responds with `changes`, those kept, each with its `id`, its days, and its `author`: the user calling, or none for an automation. Each call keeps changes of their own, the same as ones kept or not, and the latest decides. |
| `aula_connect.update_pack_standard` | Applies `changes`, as `add_pack_change` takes them, to the standard for each child whose device `device_id` lists, all or none, leaving the changes kept as they are. |
| `aula_connect.set_pack_thing_icon` | Gives the thing named `thing`, whatever its capitals, the `icon`, an `mdi:` icon, or none where it is left out, wherever it is brought. Responds with the `thing`. |
| `aula_connect.delete_pack_change` | Deletes the change `change_id`. A change not kept is deleted already: it is no error, and nothing is saved. |

Each responds, where asked, as its websocket command answers.

```yaml
action: aula_connect.add_pack_change
data:
  device_id: ["{{ device_id('image.aula_alma_school_picture') }}"]
  start: "2027-01-04"
  end: "2027-01-09"
  changes:
    - kind: replace
      where:
        kind: subject
        name: Idræt # PE, as Aula names it
      thing: Outdoor shoes
      replaces: Indoor shoes
```

## Actions

**Probe widget services** (`aula_connect.probe_widgets`) learns, in one run, how each Aula widget
with a login of its own - such as IST's into Tabulex - logs the guardian in, and what its service
loads and answers, to learn how a child could be reported sick there. It follows each login as a
browser does, but never into Aula's, MitID's or UniLogin's own logins; reads the scripts of the
page it ends at; and reads with GET the addresses the service's own code names, but never one
whose name tells of a change, such as delete, save, send or report. With `reads`, it also reads
the addresses given, and refuses any whose path or query tells of a change, reading nothing. It responds with how each step, page and answer is built - host, path,
status, the names of fields and cookies, a page's title and headings, the scripts' text, and
each JSON answer by its shape and pseudonymised as the diagnostics pseudonymise Aula's - never a
value of a token, cookie or field. It posts nothing but each login's own forms. Only an
administrator may use it. The diagnostics hold its latest report.

**Read from Aula** (`aula_connect.read`) reads one method of Aula's API and answers as the
diagnostics do: every id, name, contact detail and link replaced by another of the same length,
and no token. Only an administrator may use it. Use it to see what Aula sends where the
integration does not read it yet. The method is chosen from those known to exist, listed with their
parameters in the library's [catalog of Aula's methods](https://github.com/HairingX/aula_connect/blob/main/docs/aula-methods.md),
or typed as Aula spells it; an unlisted one is read where its name starts with `get` or `find`
after its area. It never reads a method that changes Aula or hands out a token, nor the text of
messages or a secure document. `reveal` keeps the values under the keys it
names as Aula sent them, such as `["widgetCategory"]` for a field of a module not known yet, or the
whole answer with `true`; what is revealed is no longer anonymous, so share it only in private.
The MitID user ID and every token stay hidden. The method is asked with GET; with `body`, it is
asked with POST and the body as JSON, as Aula asks some of the methods that get, such as the
calendar's events. A known method asked by POST needs a body:

```yaml
action: aula_connect.read
data:
  config_entry_id: <the Aula Connect entry>
  method: profiles.getProfileContext
  params:
    portalrole: guardian
response_variable: answer
```

```yaml
action: aula_connect.read
data:
  config_entry_id: <the Aula Connect entry>
  method: calendar.getEventsByProfileIdsAndResourceIds
  body:
    instProfileIds: [1234567]
    resourceIds: []
    start: "2026-11-16 00:00:00.0000+01:00"
    end: "2026-11-23 00:00:00.0000+01:00"
  reveal: ["id"]
response_variable: answer
```

## Troubleshooting

- **No page opens after Next.** Use the link in the dialog. Home Assistant must be reached at the
  same address in the browser as the one the setup was started from.
- **The login fails.** Select **Next** on the error to start a new login.
- **The entities are unavailable.** Aula could not be read; the log says why. Aula Connect tries
  again by itself.
- **Aula sends a value Aula Connect does not know.** Such as a new status of a child's presence:
  what it stands for is unknown, and a notice under Settings > System > Repairs names the field
  and the value, whatever is chosen under **Configure**. One notice stands for every login; its
  **Learn more** leads to [how to report it](CONTRIBUTING.md). It is kept across restarts, and
  goes once an update of Aula Connect knows the value, or the last login is removed.
- **Aula sends something else Aula Connect does not know.** Nothing is said of it, but in the log at
  debug level and in the diagnostics, unless **Tell me when Aula sends something new** is chosen
  under **Configure**, for those who test and help develop Aula Connect. Then a notice under
  Settings > System > Repairs names what - a notification of an unknown kind, an answer that could not be read, a new
  version of Aula's API, one notice for each - and asks for the diagnostics; its **Learn more**
  leads to [how to report it](CONTRIBUTING.md). A notice goes away by
  itself once Aula has not sent it again for a day, a restart or a reload counted in. A notice
  ignored stays ignored.
- **Something looks wrong.** Download the diagnostics from the integration's entry. They read
  Aula once more, from the start of this week and three weeks on, the birthdays for a year on,
  and hold what it answers - the messages of every thread of the newest page already read, never
  of one unread or marked sensitive, the contact list of children of every group of the children,
  and every other method of Aula's that only reads, such as the posts, the gallery, the common
  files and the closed days and opening hours, the first items of each list one by one - with each answer's headers and when
  it came, and the newest failure of each request, an error such as a timeout among them, even
  where it later succeeded. The MitID user ID and every token are hidden wherever they stand. All
  the answers say is replaced, but how they are built: every word of every text, every id, code,
  e-mail address, phone number, address and link gets another of the same length - "Alma" by
  "Pyny", the same each time - so that what belongs together still does, and the text takes as
  much room as the original. Kept are the keys, the kinds Aula names, such as a message's type or a
  notification's area, HTML's tags, dates, times and numbers that are no ids. Read the file through
  before sharing it all the same. They also say, under `read_failures`, each of Aula Connect's
  own reads whose latest attempt failed - the news, the albums, the contact groups and lists, a
  child's coming and going, and each part of the regular read, such as the threads - with the
  error and when it came, until that read succeeds. A thread marked sensitive is never read. The secret
  that picks the replacements is kept in Home Assistant only. To see more, turn on debug logging
  under the integration's entry: it logs the libraries too, and how long each request to Aula
  took, by the name of Aula's method alone ("Finished gallery.getMedia in 1.250 seconds"). A debug
  log can hold your children's data: read it through before sharing it.

## Removal

1. Under **Settings > Devices & services**, open **Aula Connect**, and select **Delete** in the
   menu of each login. Its tokens are deleted with it.
2. In HACS, remove Aula Connect, and restart Home Assistant.
