# Aula Connect API

The websocket commands, actions and entities of Aula Connect, the integration for Aula. A client reads a value of an open enum it does not know as `unknown`. An open enum whose fallback is `unknown` is one where Aula Connect sends `unknown` for a value from Aula it does not know, and raises a repair issue naming that value. An open enum without a fallback is computed by Aula Connect: it never sends `unknown`, and may gain values in a later revision. API 1, revision 5.

Every client of Aula Connect - a frontend, a script, another integration - uses the same API: the
websocket commands below, the actions, and the entities. This reference is generated from the
contract in `api/aula_connect.api.json`, a JSON Schema (draft 2020-12) that the tests hold the
integration to; the contract is the authority, and this page says the same in words.

## How the commands work

- A command is a websocket message with `id` and `type`, the command's name, and the fields its
  request lists; a field not listed is refused with `invalid_format`.
- A **command** answers once with its result. A **subscription** answers with a `null` result
  once it is set up, then sends its data as events: at once, then only when it changed, never the
  same twice. Where a subscription ends, it sends `{"ended": true}` once, when the login is
  unloaded, or for a subscription about a child when the child's device is disabled, and nothing
  after; the client subscribes again.
- A **change** acts in Aula, or in what Aula Connect keeps, on a user's explicit act. It takes
  `request_key`, a key of the client's own, new for every act. A change Aula answered with an
  error is read back: found done, it answers as done with `after_error: true`; otherwise it is
  refused, and a change that cannot be told is listed by `aula_connect/unsettled/subscribe` until
  it is.
- A `request_key` is the Home Assistant user's own: two users' keys never meet. What became of
  the change sent with it is kept a day (`request_kept_seconds`): the same key sent again with the
  same command and arguments answers as the first did - done, refused or failed alike - and sends
  nothing again, so a retry meant to send anew takes a new key. Arguments are the same once every
  field that is null or at its default is left out, at any depth. The key sent with another
  command or other arguments is refused with `request_conflict`, and while the first call is
  still made ready, with `in_progress`. `aula_connect/request/get` tells what became of a key.
- An error has a `code`, a `message` in English for logs, and, where Aula Connect raises it, a
  `translation_key`, the stable identifier to act on, with `translation_domain` and
  `translation_placeholders`. Errors Home Assistant raises by itself carry only `code` and
  `message`.
- An enum is **closed** where a client sends it: a value is added only with a new major API. An
  **open** enum is one Aula Connect sends, and it may gain values. A client reads a value of an
  open enum it does not know as `unknown`.
- An open enum whose fallback is `unknown` is one where Aula Connect sends `unknown` for a value
  from Aula it does not know, and raises a repair issue naming that value. An open enum without a
  fallback is computed by Aula Connect: it never sends `unknown`, and may gain values in a later
  revision.
- `null` and an empty list are always sent as such: a field listed is always present.
- A client ignores a field of an answer or an event it does not know, and reads an unknown error
  key by its `code`.
- Within major API 1, a revision only adds: a command, an action, an optional request field, an
  answer field, an event's or an event entity's data field, an open enum's value, an error key
  under an existing code, a placeholder, an entity or an attribute.

## Limits

A limit whose name ends in `_min` is the least a request may give; every other is the most.

| Limit | Value |
| --- | --- |
| `week_days` | 21 |
| `plan_days` | 21 |
| `opening_hours_days` | 62 |
| `child_ids` | 20 |
| `thread_ids` | 10 |
| `vacation_request_days` | 62 |
| `pack_changes` | 50 |
| `comment` | 250 |
| `pickup_name_min` | 2 |
| `pickup_name_max` | 100 |
| `reply_text` | 6600 |
| `participants` | 20 |
| `request_key` | 64 |
| `vacation_request_comment` | 1000 |
| `exit_with` | 200 |
| `pack_text` | 200 |
| `icon` | 100 |
| `vacation_years` | 1 |
| `request_kept_seconds` | 86400 |
| `text_id` | 64 |
| `day_days` | 21 |
| `plan_ahead_years` | 1 |

## Groups of changes

Two changes of the same group can clash: one is held back while the other is not yet known done.

| Change | Groups |
| --- | --- |
| `album/mark_seen` | `album` |
| `event/answer` | `answer` |
| `meeting/book` | `meeting` |
| `meeting/decline` | `meeting` |
| `meeting/move` | `meeting` |
| `notification/clear` | `notifications` |
| `pickup/create` | `pickup` |
| `pickup/delete` | `pickup` |
| `plan/repeat/delete` | `plan` |
| `plan/save` | `pickup`, `plan` |
| `post/mark_seen` | `post` |
| `sick/report` | `sick` |
| `sick/undo` | `sick` |
| `thread/mark_read` | `read` |
| `thread/mark_unread` | `read` |
| `thread/reply` | `read`, `reply` |
| `vacation/create` | `vacation` |
| `vacation/delete` | `vacation` |
| `vacation_request/answer` | `request` |

## Errors

The placeholders each translation key's errors carry in `translation_placeholders`, always all of them, each a text.

| Translation key | Placeholders |
| --- | --- |
| `cannot_connect` | `error`: What went wrong, in English, for logs. |
| `child_not_found` | `child_id`: The child's id asked for. |
| `contact_group_not_found` | `contact_group_id`: The contact group's id asked for. |
| `device_not_child` | `device_id`: The device's id given. |
| `entry_not_loaded` | none |
| `event_not_answerable` | `reason`: Why, in English, for logs. |
| `event_not_found` | `event_id`: The event's id asked for. |
| `in_progress` | none |
| `invalid_period` | `days`: The most days the period may cover. |
| `invalid_request` | `reason`: Why, in English, for logs. |
| `login_expired` | none |
| `media_not_found` | `media_id`: The picture's or video's id asked for. |
| `meeting_time_not_booked` | none |
| `message_too_long` | `reason`: Why, in English, for logs. |
| `method_not_read_only` | `method`: The method of Aula's API asked for.; `reason`: Why, in English, for logs. |
| `no_custody` | none |
| `no_sick_route` | none |
| `not_cleared` | `kind`: The part of Aula whose notifications were asked to be cleared. |
| `not_done` | none |
| `not_sent` | `error`: What went wrong, in English, for logs. |
| `not_written` | `error`: What went wrong, in English, for logs. |
| `outcome_unknown` | `unsettled_id`: The id of the listed change that holds the answer, as `aula_connect/unsettled/subscribe` lists it. |
| `pack_change_icon` | none |
| `pack_change_period` | none |
| `pack_change_replaces` | none |
| `pack_change_thing` | none |
| `pack_change_where` | none |
| `pickup_not_found` | `pickup_id`: The id of the name asked for. |
| `plan_day_closed` | `date`: The day refused, `YYYY-MM-DD`. |
| `plan_day_past` | `date`: The day refused, `YYYY-MM-DD`. |
| `plan_day_too_far` | `date`: The day refused, `YYYY-MM-DD`. |
| `plan_day_unsupported` | `date`: The day refused, `YYYY-MM-DD`. |
| `plan_day_vacation` | `date`: The day refused, `YYYY-MM-DD`. |
| `plan_day_weekend` | `date`: The day refused, `YYYY-MM-DD`. |
| `plan_outside_hours` | `open`: The earliest time the day takes, `HH:MM`.; `close`: The latest time the day takes, `HH:MM`.; `field`: The time outside them: `entry`, `exit`, `self_decider_start` or `self_decider_end`.; `date`: The day refused, `YYYY-MM-DD`. |
| `post_not_found` | `post_id`: The post's id asked for. |
| `probe_read_changes` | `address`: The address asked to be read that names a change. |
| `request_conflict` | none |
| `right_missing` | `right`: The right missing. |
| `sick_report_final` | none |
| `sick_report_unprepared` | none |
| `slot_taken` | none |
| `task_not_found` | `task_id`: The task's id asked for. |
| `thing_not_brought` | `thing`: The thing asked for, as it was given. |
| `thing_not_found` | `thing`: The thing asked for, as it was given. |
| `thread_not_found` | `thread_id`: The thread's id asked for. |
| `thread_sensitive` | none |
| `threads_child_or_page` | none |
| `unsettled` | `unsettled_id`: The id of the listed change that holds the answer, as `aula_connect/unsettled/subscribe` lists it.; `same`: `true` where the change held back is the same as the listed change, `false` where it only clashes with it. |
| `unsettled_not_found` | none |
| `vacation_not_found` | `vacation_id`: The vacation's id asked for. |
| `vacation_request_not_found` | `vacation_request_id`: The vacation request's id asked for. |
| `plan_field_missing` | `field`: What the plan lacks: `scope`, `exit_type`, `exit`, `exit_with`, `self_decider_start`, `self_decider_end`, `entry` or `spare_time`. |
| `plan_times_order` | `first`: The time that must come first: `entry`, `self_decider_start` or `spare_time.start`.; `then`: The time it must come before: `exit`, `self_decider_start`, `self_decider_end` or `spare_time.end`.; `date`: The day refused, `YYYY-MM-DD`. |
| `plan_repeat_end` | `reason`: `before_day`, before the plan's day, or `too_far`, more than a year after today.; `day`: Excluded: the earliest end the repeat takes for `before_day`, the latest for `too_far`, `YYYY-MM-DD`. |
| `pickup_name_length` | `min`: The fewest characters a name has once stripped.; `max`: The most. |
| `plan_go_home_with_unknown` | `name`: The name given, by its words. |
| `vacation_period` | `reason`: `start_past`, it starts before today; `end_before_start`, it ends before it starts; or `end_too_far`, more than a year after it starts. |
| `vacation_request_day_unanswered` | `date`: The weekday of the request left unanswered, `YYYY-MM-DD`. |
| `vacation_request_times_missing` | `date`: The day the child comes without its entry or exit, `YYYY-MM-DD`. |
| `vacation_request_day_locked` | `date`: The day answered that cannot be, `YYYY-MM-DD`.; `reason`: Why, as a request's day's `locked` tells it: `today_or_past`, `closed` or `deadline`. |
| `event_answer_scope_missing` | none |
| `event_participants_none` | none |
| `event_participants_too_many` | `room`: How many may still come, the guardian's own earlier acceptance counted. |

## Commands

| Command | Kind | Right | Action |
| --- | --- | --- | --- |
| `aula_connect/album/get` | command | `gallery_read` | `get_album` |
| `aula_connect/album/mark_opened` | command | `gallery_seen` |  |
| `aula_connect/album/mark_seen` | change | `gallery_seen` | `mark_album_seen` |
| `aula_connect/album/subscribe` | subscription | `gallery_read` | `get_albums` |
| `aula_connect/child/subscribe` | subscription |  |  |
| `aula_connect/child/thread/list` | command | `messages_reply` | `get_threads` |
| `aula_connect/contact_group/get` | command | `contacts` |  |
| `aula_connect/contact_group/subscribe` | subscription | `contacts` |  |
| `aula_connect/event/answer` | change | `event_answers` | `answer_event` |
| `aula_connect/event/get` | command |  | `get_event` |
| `aula_connect/go_home_with/list` | command | `presence_plans` | `get_go_home_with` |
| `aula_connect/info` | command |  |  |
| `aula_connect/media/mark_seen` | command | `gallery_seen` |  |
| `aula_connect/meeting/book` | change | `event_answers` | `book_meeting_time` |
| `aula_connect/meeting/decline` | change | `event_answers` | `decline_meeting` |
| `aula_connect/meeting/move` | change | `event_answers` | `move_meeting_time` |
| `aula_connect/notification/clear` | change | `clear_notifications` | `clear_notifications` |
| `aula_connect/notification/list` | command | `unread` |  |
| `aula_connect/opening_hours/get` | command |  | `get_opening_hours` |
| `aula_connect/pack/change/create` | change | `pack_changes` | `add_pack_change` |
| `aula_connect/pack/change/delete` | command | `pack_changes` | `delete_pack_change` |
| `aula_connect/pack/preview` | command | `pack_changes` |  |
| `aula_connect/pack/standard/update` | change | `pack_changes` | `update_pack_standard` |
| `aula_connect/pack/thing/update` | command | `pack_changes` | `set_pack_thing_icon` |
| `aula_connect/pack/tick` | command |  |  |
| `aula_connect/pickup/create` | change | `presence_plans` | `add_pickup` |
| `aula_connect/pickup/delete` | change | `presence_plans` | `delete_pickup` |
| `aula_connect/plan/overlap/get` | command | `presence_plans` | `get_plan_overlap` |
| `aula_connect/plan/repeat/delete` | change | `presence_plans` | `delete_plan_repeat` |
| `aula_connect/plan/save` | change | `presence_plans` | `save_plan` |
| `aula_connect/plan/subscribe` | subscription |  | `get_plans` |
| `aula_connect/post/mark_seen` | change | `news_seen` | `mark_post_seen` |
| `aula_connect/post/subscribe` | subscription | `news_read` | `get_posts` |
| `aula_connect/refresh` | command | by kind |  |
| `aula_connect/request/get` | command |  |  |
| `aula_connect/sick/check` | command | `sick_reports` | `check_sick_report` |
| `aula_connect/sick/report` | change | `sick_reports` | `report_sick` |
| `aula_connect/sick/undo` | change | `sick_reports` | `undo_sick` |
| `aula_connect/task/tick` | command |  |  |
| `aula_connect/thread/get` | command | `messages_read` | `get_thread` |
| `aula_connect/thread/list` | command | `messages_read` | `get_threads` |
| `aula_connect/thread/mark_read` | change | `messages_mark_read` | `mark_thread_read` |
| `aula_connect/thread/mark_unread` | change | `messages_mark_read` | `mark_thread_unread` |
| `aula_connect/thread/reply` | change | `messages_reply` | `reply_to_thread` |
| `aula_connect/thread/subscribe` | subscription | `messages_read` | `get_threads` |
| `aula_connect/unread/subscribe` | subscription | `unread` | `get_notifications` |
| `aula_connect/unsettled/check` | command |  | `check_change` |
| `aula_connect/unsettled/subscribe` | subscription |  |  |
| `aula_connect/vacation/create` | change | `vacations` | `add_vacation` |
| `aula_connect/vacation/delete` | change | `vacations` | `delete_vacation` |
| `aula_connect/vacation/list` | command |  | `get_vacations` |
| `aula_connect/vacation_request/answer` | change | `vacation_requests` | `answer_vacation_request` |
| `aula_connect/vacation_request/list` | command |  | `get_vacation_requests` |
| `aula_connect/week/subscribe` | subscription |  |  |
| `aula_connect/day/subscribe` | subscription |  | `get_days` |

### `aula_connect/album/get`

An album and a page of its pictures and videos, the newest first; it only reads.

A command, since revision 1. It takes the right `gallery_read`. The action `get_album` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `album_id` | [aula_id](#aula_id) | yes |  |
| `page` | integer, at least 0 | no | 0 is the first page; the integration sets the page size. Default `0`. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `album` | [album](#album) or null | yes |  |
| `media_count` | integer, at least 0 | yes |  |
| `more` | boolean | yes |  |
| `media` | list of [media](#media) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/album/get", "entry_id": "x", "album_id": 1}
```

### `aula_connect/album/mark_opened`

Delete an album's own notifications, that it was shared or had pictures added, as opening it in Aula does; not listed, and nothing is asked of Aula where there is nothing to delete.

A command, since revision 1. It takes the right `gallery_seen`.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `album_id` | [aula_id](#aula_id) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `notifications_deleted` | integer, at least 0 | yes | How many of Aula's notifications of it went. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/album/mark_opened", "entry_id": "x", "album_id": 1}
```

### `aula_connect/album/mark_seen`

Delete the badges of every unseen picture of the album.

A change, since revision 1. It takes the right `gallery_seen`. The action `mark_album_seen` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `album_id` | [aula_id](#aula_id) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |
| `notifications_deleted` | integer, at least 0 | yes | How many of Aula's notifications of it went. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/album/mark_seen", "entry_id": "x", "album_id": 1, "request_key": "k1"}
```

### `aula_connect/album/subscribe`

The login's newest albums, never sent older than 45 minutes, as Aula's links to the pictures expire within the hour.

A subscription, since revision 1. It takes the right `gallery_read`. The action `get_albums` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `albums` | list of [album](#album) | yes |  |

It ends with `{"ended": true}` when the login is unloaded.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/album/subscribe", "entry_id": "x"}
```

### `aula_connect/child/subscribe`

The children of every loaded login, the user's own logins first, then in entry order, each with the facts of it that are no date's; sent anew when rights, devices, entries, persons, profiles, pictures or those facts change, and at the institutions' midnight. It never ends.

A subscription, since revision 1.

**Request**

An empty object.

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `children` | list of object | yes |  |
| `children[].entry_id` | text | yes |  |
| `children[].child_id` | [aula_id](#aula_id) | yes |  |
| `children[].first_name` | text | yes |  |
| `children[].name` | text | yes |  |
| `children[].institution_name` | text or null | yes |  |
| `children[].picture_entity` | text or null | yes | The child's image entity. |
| `children[].guardian` | text | yes | The name of the login's guardian. |
| `children[].own` | boolean | yes | Whether the login is the user's own: theirs, or no one's. |
| `children[].rights` | list of [right](#right) | yes | What the user may do through the login. |
| `children[].registers_presence` | boolean or null | yes | Whether the latest daily overviews read list the child; null until read. |
| `children[].sick_route` | [sick_route](#sick_route) or null | yes | Null until read. |
| `children[].sick_report` | [sick_report](#sick_report) or null | yes | Null until the route is read, and while the latest overview read fails. |
| `children[].vacation_requests_pending` | integer, at least 0 or null | yes | The vacation requests waiting for an answer; null until read. |
| `children[].timetable` | boolean or null | yes | Whether the child has lessons: true where a held lesson is read around today or was in the last 60 days; false where none was in 60 days; null until then. |

It never ends.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |

**Example**

```json
{"id": 1, "type": "aula_connect/child/subscribe"}
```

### `aula_connect/child/thread/list`

The threads about the child that can be replied in, and the one remembered for it.

A command, since revision 1. It takes the right `messages_reply`. The action `get_threads` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `thread_ids` | list of [aula_id](#aula_id), at most 10 items | no | Threads to find further back than the newest page. Default `[]`. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `threads` | list of [thread](#thread) | yes |  |
| `remembered` | object or null | yes |  |
| `remembered.thread_id` | [aula_id](#aula_id) | yes |  |
| `remembered.stale` | boolean | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/child/thread/list", "entry_id": "x", "child_id": 1}
```

### `aula_connect/contact_group/get`

A group's contact list: every child in Aula's order, each with its guardians and what each lets Aula show; kept in memory a week at the most.

A command, since revision 1. It takes the right `contacts`.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `contact_group_id` | [aula_id](#aula_id) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `contact_group` | object | yes |  |
| `contact_group.id` | [aula_id](#aula_id) | yes |  |
| `contact_group.name` | text | yes |  |
| `children` | list of object | yes |  |
| `children[].id` | [aula_id](#aula_id) | yes |  |
| `children[].own` | boolean | yes | One of the household's own. |
| `children[].name` | text | yes |  |
| `children[].first_name` | text | yes |  |
| `children[].picture` | text or null | yes | Home Assistant's own address of the child's picture, signed for the user; null where Aula has none. Since revision 5. A browser is told to keep nothing of it. |
| `children[].guardians` | list of object | yes |  |
| `children[].guardians[].id` | [aula_id](#aula_id) | yes |  |
| `children[].guardians[].name` | text | yes |  |
| `children[].guardians[].first_name` | text | yes |  |
| `children[].guardians[].relation` | text | yes | Empty where not told. |
| `children[].guardians[].address` | text or null | yes |  |
| `children[].guardians[].home_phone` | text or null | yes |  |
| `children[].guardians[].mobile_phone` | text or null | yes |  |
| `children[].guardians[].work_phone` | text or null | yes |  |
| `children[].guardians[].email` | text or null | yes |  |
| `children[].guardians[].picture` | text or null | yes | Home Assistant's own address of the guardian's picture, signed for the user; null where Aula has none. Since revision 5. A browser is told to keep nothing of it. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `not_found` | `contact_group_not_found` | `contact_group_id` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/contact_group/get", "entry_id": "x", "contact_group_id": 1}
```

### `aula_connect/contact_group/subscribe`

The groups the login's children are in, for their contact lists; read when a subscription starts and they are a week old.

A subscription, since revision 1. It takes the right `contacts`.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `contact_groups` | list of object | yes |  |
| `contact_groups[].id` | [aula_id](#aula_id) | yes |  |
| `contact_groups[].name` | text | yes |  |
| `contact_groups[].default` | boolean | yes | The one Aula's portal shows first. |
| `contact_groups[].child_ids` | list of [aula_id](#aula_id) | yes |  |

It ends with `{"ended": true}` when the login is unloaded.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/contact_group/subscribe", "entry_id": "x"}
```

### `aula_connect/event/answer`

Answer an invitation.

A change, since revision 1. It takes the right `event_answers`. The action `answer_event` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `answer` | [event_answer](#event_answer) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |
| `occurrence` | [day](#day) or null | no | The time's day where the answer is for it alone. |
| `adult_count` | integer, 0 to 20 or null | no |  |
| `child_count` | integer, 0 to 20 or null | no |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `not_found` | `event_not_found` | `event_id` |
| `service_validation_error` | `event_not_answerable` | `reason` |
| `service_validation_error` | `event_answer_scope_missing` |  |
| `service_validation_error` | `event_participants_none` |  |
| `service_validation_error` | `event_participants_too_many` | `room` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/event/answer", "entry_id": "x", "event_id": 1, "answer": "accepted", "request_key": "k1"}
```

### `aula_connect/event/get`

What Aula tells of one event alone, as it concerns the guardian, the login's children it invites and the child asked for; read now.

A command, since revision 1. The action `get_event` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `child_id` | [aula_id](#aula_id) or null | no |  |
| `occurrence` | [day](#day) or null | no | The day of the time asked, where the event repeats. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `event` | [event_detail](#event_detail) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_found` | `event_not_found` | `event_id` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/event/get", "entry_id": "x", "event_id": 1}
```

### `aula_connect/go_home_with/list`

The children the child may go home with; it only reads.

A command, since revision 1. It takes the right `presence_plans`. The action `get_go_home_with` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `children` | list of object | yes |  |
| `children[].name` | text | yes |  |
| `children[].group` | text or null | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/go_home_with/list", "entry_id": "x", "child_id": 1}
```

### `aula_connect/info`

The API's version: a client calls it first on every connection, and refuses another api.

A command, since revision 1.

**Request**

An empty object.

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `api` | `1` | yes |  |
| `revision` | integer, at least 1 | yes |  |
| `version` | text | yes | The integration's version. |
| `change_groups` | map of text to list of [change_group](#change_group) | yes | Each change command's groups; two changes clash where their groups meet. |
| `deprecated` | list of [deprecation](#deprecation) | yes | What is to be removed with the next major API, as the contract's `deprecations` lists it. |
| `time_zone` | `"Europe/Copenhagen"` | yes | The time zone of every day and time of day the API sends or takes. |
| `limits` | object | yes | The contract's limits, by name: the most days a range asks for, the lengths of texts and the counts a request may hold. |
| `limits.week_days` | integer, at least 0 | yes |  |
| `limits.plan_days` | integer, at least 0 | yes |  |
| `limits.opening_hours_days` | integer, at least 0 | yes |  |
| `limits.child_ids` | integer, at least 0 | yes |  |
| `limits.thread_ids` | integer, at least 0 | yes |  |
| `limits.vacation_request_days` | integer, at least 0 | yes |  |
| `limits.pack_changes` | integer, at least 0 | yes |  |
| `limits.comment` | integer, at least 0 | yes |  |
| `limits.pickup_name_min` | integer, at least 0 | yes |  |
| `limits.pickup_name_max` | integer, at least 0 | yes |  |
| `limits.reply_text` | integer, at least 0 | yes |  |
| `limits.participants` | integer, at least 0 | yes |  |
| `limits.request_key` | integer, at least 0 | yes |  |
| `limits.vacation_request_comment` | integer, at least 0 | yes |  |
| `limits.exit_with` | integer, at least 0 | yes |  |
| `limits.pack_text` | integer, at least 0 | yes |  |
| `limits.icon` | integer, at least 0 | yes |  |
| `limits.vacation_years` | integer, at least 0 | yes |  |
| `limits.request_kept_seconds` | integer, at least 0 | yes |  |
| `limits.text_id` | integer, at least 0 | yes |  |
| `limits.day_days` | integer, at least 0 | yes |  |
| `limits.plan_ahead_years` | integer, at least 0 | yes |  |
| `notification_kinds` | map of text to object | yes | Each kind of what is unread, with whether Aula clears its notifications at once, and with which kinds. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |

**Example**

```json
{"id": 1, "type": "aula_connect/info"}
```

### `aula_connect/media/mark_seen`

Delete the badges that a picture is new or that the guardian is tagged in it, as opening it in Aula does; not listed.

A command, since revision 1. It takes the right `gallery_seen`.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `media_id` | [aula_id](#aula_id) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `notifications_deleted` | integer, at least 0 | yes | How many of Aula's notifications of it went. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/media/mark_seen", "entry_id": "x", "media_id": 1}
```

### `aula_connect/meeting/book`

Book a meeting's time for the child.

A change, since revision 1. It takes the right `event_answers`. The action `book_meeting_time` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `slot_id` | [aula_id](#aula_id) | yes |  |
| `index` | integer, at least 0 | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `not_found` | `event_not_found` | `event_id` |
| `slot_taken` | `slot_taken` |  |
| `service_validation_error` | `meeting_time_not_booked` |  |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/meeting/book", "entry_id": "x", "child_id": 1, "event_id": 1, "slot_id": 1, "index": 0, "request_key": "k1"}
```

### `aula_connect/meeting/decline`

Decline the meeting for all the child's guardians.

A change, since revision 1. It takes the right `event_answers`. The action `decline_meeting` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |
| `slot_id` | [aula_id](#aula_id) or null | no |  |
| `index` | integer, at least 0 or null | no |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `not_found` | `event_not_found` | `event_id` |
| `slot_taken` | `slot_taken` |  |
| `service_validation_error` | `meeting_time_not_booked` |  |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/meeting/decline", "entry_id": "x", "child_id": 1, "event_id": 1, "request_key": "k1"}
```

### `aula_connect/meeting/move`

Move the child's meeting time there.

A change, since revision 1. It takes the right `event_answers`. The action `move_meeting_time` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `slot_id` | [aula_id](#aula_id) | yes |  |
| `index` | integer, at least 0 | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `not_found` | `event_not_found` | `event_id` |
| `slot_taken` | `slot_taken` |  |
| `service_validation_error` | `meeting_time_not_booked` |  |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/meeting/move", "entry_id": "x", "child_id": 1, "event_id": 1, "slot_id": 1, "index": 0, "request_key": "k1"}
```

### `aula_connect/notification/clear`

Clear the guardian's notifications of the part of Aula the kind is in, or of every part with something unread.

A change, since revision 1. It takes the right `clear_notifications`. The action `clear_notifications` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `request_key` | [request_key](#request_key) | yes |  |
| `kind` | [notification_clear_kind](#notification_clear_kind) or null | no |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |
| `cleared` | list of object | yes | How many unread items of each kind it cleared. |
| `cleared[].kind` | [unread_kind](#unread_kind) | yes |  |
| `cleared[].count` | integer, at least 1 | yes |  |
| `threads_unread` | integer, at least 0 or null | yes | Where the messages were cleared, how many threads stay unread by their own read mark. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_supported` | `not_cleared` | `kind` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/notification/clear", "entry_id": "x", "request_key": "k1"}
```

### `aula_connect/notification/list`

The unread items of one kind, one by one in Aula's order, each with what it is about expanded inline.

A command, since revision 1. It takes the right `unread`.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `kind` | [unread_kind](#unread_kind) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `kind` | [unread_kind](#unread_kind) | yes |  |
| `notifications` | list of object | yes |  |
| `notifications[].key` | text | yes |  |
| `notifications[].event_type` | [event_type](#event_type) or null | yes |  |
| `notifications[].time` | [instant](#instant) or null | yes | When Aula last notified it. |
| `notifications[].child_id` | [aula_id](#aula_id) or null | yes |  |
| `notifications[].event_id` | [aula_id](#aula_id) or null | yes |  |
| `notifications[].vacation_request_id` | [aula_id](#aula_id) or null | yes | The vacation request's id, as `aula_connect/vacation_request/list` gives it; null where the item is about none. |
| `notifications[].post_id` | [aula_id](#aula_id) or null | yes |  |
| `notifications[].thread_id` | [aula_id](#aula_id) or null | yes |  |
| `notifications[].album_id` | [aula_id](#aula_id) or null | yes |  |
| `notifications[].media_ids` | list of [aula_id](#aula_id) | yes |  |
| `notifications[].common_file_id` | [aula_id](#aula_id) or null | yes |  |
| `notifications[].document_id` | [aula_id](#aula_id) or null | yes |  |
| `notifications[].title` | text or null | yes | The post's, the event's, the vacation request's or the album's, as far as the user may read it. |
| `notifications[].event` | [event_detail](#event_detail) or null | yes | The event it names, as event/get answers without a child; null where none is named or it cannot be read. |
| `notifications[].occurrence` | [day](#day) or null | yes | The day of the time it names, where the event repeats. |
| `notifications[].unseen_count` | integer, at least 0 | yes | Of pictures: how many pictures and videos it leaves unseen, at least one; 0 for every other kind. |
| `notifications[].vacation_request` | object or null | yes |  |
| `notifications[].vacation_request.id` | [aula_id](#aula_id) | yes |  |
| `notifications[].vacation_request.child_id` | [aula_id](#aula_id) | yes |  |
| `notifications[].vacation_request.title` | text | yes |  |
| `notifications[].vacation_request.start` | [day](#day) | yes |  |
| `notifications[].vacation_request.end` | [day](#day) | yes | Excluded. |
| `notifications[].vacation_request.deadline` | [day](#day) or null | yes |  |
| `notifications[].vacation_request.missing_answer` | boolean | yes | Whether the institution still waits for the guardian's answer. |
| `notifications[].thread` | [thread](#thread) or null | yes | Of messages: the thread, always; its newest message's text only for a user who reads the messages. Null for every other kind. |
| `message_notification_count` | integer, at least 0 or null | yes | Of messages: how many notifications are unread, which is what clearing the messages clears. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/notification/list", "entry_id": "x", "kind": "calendar"}
```

### `aula_connect/opening_hours/get`

The child's institution's closed days, and the institution on each date from start to end.

A command, since revision 1. The action `get_opening_hours` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded; at most opening_hours_days after start. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `closed_days` | list of object | yes |  |
| `closed_days[].name` | text | yes |  |
| `closed_days[].start` | [day](#day) | yes |  |
| `closed_days[].end` | [day](#day) | yes | Excluded. |
| `days` | list of object | yes |  |
| `days[].date` | [day](#day) | yes |  |
| `days[].institution` | [institution_day](#institution_day) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `invalid_format` | `invalid_period` | `days` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/opening_hours/get", "entry_id": "x", "child_id": 1, "start": "2026-12-14", "end": "2026-12-21"}
```

### `aula_connect/pack/change/create`

Keep dated changes to what the children bring, all or none; nothing goes to Aula.

A change, since revision 1. It takes the right `pack_changes`. The action `add_pack_change` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_ids` | list of [aula_id](#aula_id), 1 to 20 items | yes | The children, by Aula's ids; all of one login. |
| `start` | [day](#day) | yes |  |
| `changes` | list of [pack_change_request](#pack_change_request), 1 to 50 items | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |
| `end` | [day](#day) or null | no | Excluded; null until further notice. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `changes` | list of [pack_change](#pack_change) | yes | The changes kept. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `invalid_format` | `pack_change_period` |  |
| `invalid_format` | `pack_change_where` |  |
| `invalid_format` | `pack_change_thing` |  |
| `invalid_format` | `pack_change_replaces` |  |
| `invalid_format` | `pack_change_icon` |  |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/pack/change/create", "entry_id": "x", "child_ids": [1], "start": "2026-12-14", "changes": [{"kind": "replace", "where": {"kind": "thing"}}], "request_key": "k1"}
```

### `aula_connect/pack/change/delete`

Forget a dated change; one not kept is done alike.

A command, since revision 1. It takes the right `pack_changes`. The action `delete_pack_change` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `change_id` | text, at most 64 characters | yes |  |

**Answer**

An empty object.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |

**Example**

```json
{"id": 1, "type": "aula_connect/pack/change/delete", "entry_id": "x", "change_id": "x"}
```

### `aula_connect/pack/preview`

What each child would bring on date were the changes kept, and which would change nothing; it keeps nothing.

A command, since revision 1. It takes the right `pack_changes`.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_ids` | list of [aula_id](#aula_id), 1 to 20 items | yes | The children, by Aula's ids; all of one login. |
| `date` | [day](#day) | yes |  |
| `changes` | list of [pack_change_request](#pack_change_request), 0 to 50 items | yes |  |
| `standard` | boolean | no | As pack/standard/update would apply them, not as dated changes of that day. Default `false`. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `children` | list of object | yes |  |
| `children[].child_id` | [aula_id](#aula_id) | yes |  |
| `children[].pack` | list of [pack_item](#pack_item) | yes |  |
| `children[].idle` | list of integer, at least 0 | yes | The indexes of the changes that would change nothing for the child. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `invalid_format` | `pack_change_where` |  |
| `invalid_format` | `pack_change_thing` |  |
| `invalid_format` | `pack_change_replaces` |  |
| `invalid_format` | `pack_change_icon` |  |
| `home_assistant_error` | `cannot_connect` | `error` |

**Example**

```json
{"id": 1, "type": "aula_connect/pack/preview", "entry_id": "x", "child_ids": [1], "date": "2026-12-14", "changes": []}
```

### `aula_connect/pack/standard/update`

Apply changes to the standard, what the children always bring, rule by rule; nothing goes to Aula.

A change, since revision 1. It takes the right `pack_changes`. The action `update_pack_standard` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_ids` | list of [aula_id](#aula_id), 1 to 20 items | yes | The children, by Aula's ids; all of one login. |
| `changes` | list of [pack_change_request](#pack_change_request), 1 to 50 items | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

An empty object.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `invalid_format` | `pack_change_where` |  |
| `invalid_format` | `pack_change_thing` |  |
| `invalid_format` | `pack_change_replaces` |  |
| `invalid_format` | `pack_change_icon` |  |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/pack/standard/update", "entry_id": "x", "child_ids": [1], "changes": [{"kind": "replace", "where": {"kind": "thing"}}], "request_key": "k1"}
```

### `aula_connect/pack/thing/update`

Set a thing's icon wherever it is brought; setting it again sets nothing more.

A command, since revision 1. It takes the right `pack_changes`. The action `set_pack_thing_icon` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `thing` | text, 1 to 200 characters | yes | Its name, ignoring case. |
| `icon` | text matching `^mdi:`, at most 100 characters or null | yes | Null for none. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `thing` | object | yes |  |
| `thing.name` | text | yes |  |
| `thing.icon` | text or null | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `not_found` | `thing_not_found` | `thing` |
| `invalid_format` | `pack_change_icon` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/pack/thing/update", "entry_id": "x", "thing": "x", "icon": "mdi:bag-personal"}
```

### `aula_connect/pack/tick`

Tick a thing packed or not on the day it is brought, kept at home alone; every user ticks.

A command, since revision 1.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `date` | [day](#day) | yes |  |
| `thing` | text, 1 to 200 characters | yes | Its name. |
| `done` | boolean | yes |  |

**Answer**

An empty object.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_found` | `thing_not_brought` | `thing` |
| `home_assistant_error` | `cannot_connect` | `error` |

**Example**

```json
{"id": 1, "type": "aula_connect/pack/tick", "entry_id": "x", "child_id": 1, "date": "2026-12-14", "thing": "x", "done": true}
```

### `aula_connect/pickup/create`

Add a name who may collect the children. Where each child has the name already, as a guardian's or a name saved for it, matched by its words, case-folded, without a closing parenthesis, the change is done and nothing is sent.

A change, since revision 1. It takes the right `presence_plans`. The action `add_pickup` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_ids` | list of [aula_id](#aula_id), 1 to 20 items | yes | The children, by Aula's ids; all of one login. |
| `name` | text, at most 100 characters | yes | Stripped before it is saved; 2 characters at least once stripped (`pickup_name_min`), else `pickup_name_length`. |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `no_custody` |  |
| `service_validation_error` | `invalid_request` | `reason` |
| `service_validation_error` | `pickup_name_length` | `min`, `max` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/pickup/create", "entry_id": "x", "child_ids": [1], "name": "xx", "request_key": "k1"}
```

### `aula_connect/pickup/delete`

Delete a name who may collect a child.

A change, since revision 1. It takes the right `presence_plans`. The action `delete_pickup` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `pickup_id` | [aula_id](#aula_id) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `service_validation_error` | `no_custody` |  |
| `not_found` | `pickup_not_found` | `pickup_id` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/pickup/delete", "entry_id": "x", "pickup_id": 1, "request_key": "k1"}
```

### `aula_connect/plan/overlap/get`

The period of the child's plans a plan repeating from date would overwrite; it only reads.

A command, since revision 1. It takes the right `presence_plans`. The action `get_plan_overlap` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `date` | [day](#day) | yes |  |
| `repeat` | [repeat](#repeat) | no | Default `"never"`. |
| `repeat_end` | [day](#day) or null | no | Excluded. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `overlap` | object or null | yes |  |
| `overlap.start` | [day](#day) | yes |  |
| `overlap.end` | [day](#day) or null | yes | Excluded; null for no end. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `no_custody` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/plan/overlap/get", "entry_id": "x", "child_id": 1, "date": "2026-12-14"}
```

### `aula_connect/plan/repeat/delete`

Delete a series from that day on.

A change, since revision 1. It takes the right `presence_plans`. The action `delete_plan_repeat` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `plan_id` | [aula_id](#aula_id) | yes |  |
| `date` | [day](#day) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `no_custody` |  |
| `service_validation_error` | `plan_day_past` | `date` |
| `service_validation_error` | `plan_day_weekend` | `date` |
| `service_validation_error` | `plan_day_too_far` | `date` |
| `service_validation_error` | `plan_day_closed` | `date` |
| `service_validation_error` | `plan_day_vacation` | `date` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/plan/repeat/delete", "entry_id": "x", "child_id": 1, "plan_id": 1, "date": "2026-12-14", "request_key": "k1"}
```

### `aula_connect/plan/save`

Save a day's plan, or a series from it.

A change, since revision 1. It takes the right `presence_plans`. The action `save_plan` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `date` | [day](#day) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |
| `exit_type` | [exit_type](#exit_type) or null | no |  |
| `entry` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `exit` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `exit_with` | text, at most 200 characters or null | no | Who the child goes home with, by name; null for none. For `picked_up_by`, a guardian's name or a name saved for the child, matched by its words, case-folded, without a closing parenthesis, is sent as Aula names it - a guardian's with their relation in parentheses - where one alone has it; any other name is first saved as one who may collect the child, in the same change. For `go_home_with`, one of the children `go_home_with/list` lists: by its name and group as Aula names it, or by its name where one listed child alone has it; it is sent as Aula names it, else `plan_go_home_with_unknown`. |
| `self_decider_start` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `self_decider_end` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `comment` | text, at most 250 characters or null | no |  |
| `spare_time` | object or null | no |  |
| `spare_time.start` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `spare_time.end` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `spare_time.comment` | text, at most 250 characters or null | no |  |
| `repeat` | [repeat](#repeat) | no | Default `"never"`. |
| `repeat_end` | [day](#day) or null | no | Excluded; null for no end. |
| `scope` | [plan_scope](#plan_scope) or null | no | Required where the date's plan is a day of a series: `day` saves the day alone, as not repeating, with the series' end, and `repeat` and `repeat_end` are not used; `series` saves the series from the day, with `repeat` and `repeat_end` the series' as they are to be saved. Else `plan_field_missing`. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `no_custody` |  |
| `service_validation_error` | `plan_day_past` | `date` |
| `service_validation_error` | `plan_day_weekend` | `date` |
| `service_validation_error` | `plan_day_too_far` | `date` |
| `service_validation_error` | `plan_day_closed` | `date` |
| `service_validation_error` | `plan_day_vacation` | `date` |
| `service_validation_error` | `plan_day_unsupported` | `date` |
| `service_validation_error` | `plan_outside_hours` | `open`, `close`, `field`, `date` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_found` | `pickup_not_found` | `pickup_id` |
| `service_validation_error` | `plan_field_missing` | `field` |
| `service_validation_error` | `plan_times_order` | `first`, `then`, `date` |
| `service_validation_error` | `plan_repeat_end` | `reason`, `day` |
| `service_validation_error` | `pickup_name_length` | `min`, `max` |
| `service_validation_error` | `plan_go_home_with_unknown` | `name` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/plan/save", "entry_id": "x", "child_id": 1, "date": "2026-12-14", "request_key": "k1"}
```

### `aula_connect/plan/subscribe`

A child's coming and going, every day of the range, weekends included; read again while subscribed once a quarter of an hour old, and sent anew at the institutions' midnight.

A subscription, since revision 1. The action `get_plans` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded; at most plan_days after start. |

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes |  |
| `days` | list of object | yes |  |
| `days[].date` | [day](#day) | yes |  |
| `days[].plan` | [plan](#plan) or null | yes | The date's plan; null where the child does not attend the institution that day, the plans were not read, or Aula registers no presence of the child and holds no plan of it that day. |
| `days[].locked` | [locked](#locked) or null | yes |  |
| `days[].bounds` | object or null | yes | The institution's general or specific hours of the date, both included, a plan's times are held to; null otherwise. |
| `days[].bounds.earliest` | [time_of_day](#time_of_day) | yes |  |
| `days[].bounds.latest` | [time_of_day](#time_of_day) | yes |  |
| `days[].listed` | list of text | yes | The ids of the changes of the child's times that `aula_connect/unsettled/subscribe` lists to the user and that cover the date, a series on each date it repeats on. |
| `types` | list of [exit_type](#exit_type) | yes | The ways home the child offers, in Aula's order. |
| `fields` | object | yes | What the family may set. |
| `fields.entry` | boolean | yes |  |
| `fields.exit` | boolean | yes |  |
| `fields.spare_time` | boolean | yes |  |
| `custody` | boolean | yes | Whether the guardian may plan for the child. |
| `pickup` | object | yes |  |
| `pickup.parents` | list of object | yes |  |
| `pickup.parents[].name` | text | yes |  |
| `pickup.parents[].relation` | text or null | yes |  |
| `pickup.parents[].key` | text | yes | The name's identity: its words joined by single spaces, case-folded. |
| `pickup.parents[].text` | text | yes | How Aula's portal names the guardian to fetch the child, and plans and `often` hold them: their name, and their relation in parentheses where Aula has one. |
| `pickup.others` | list of object | yes |  |
| `pickup.others[].id` | [aula_id](#aula_id) | yes |  |
| `pickup.others[].name` | text | yes |  |
| `pickup.others[].key` | text | yes | The name's identity: its words joined by single spaces, case-folded. |
| `often` | object | yes | The times and names used in the days kept, most used first. |
| `often.entry` | list of object | yes |  |
| `often.entry[].value` | text | yes |  |
| `often.entry[].count` | integer, at least 1 | yes |  |
| `often.entry[].last_used` | [day](#day) | yes | The last day remembered it was used on. |
| `often.exit` | list of object | yes |  |
| `often.exit[].value` | text | yes |  |
| `often.exit[].count` | integer, at least 1 | yes |  |
| `often.exit[].last_used` | [day](#day) | yes | The last day remembered it was used on. |
| `often.picked_up_by` | list of object | yes |  |
| `often.picked_up_by[].value` | text | yes |  |
| `often.picked_up_by[].count` | integer, at least 1 | yes |  |
| `often.picked_up_by[].last_used` | [day](#day) | yes | The last day remembered it was used on. |

It ends with `{"ended": true}` when the login is unloaded, or when the child's device is disabled.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `invalid_format` | `invalid_period` | `days` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/plan/subscribe", "entry_id": "x", "child_id": 1, "start": "2026-12-14", "end": "2026-12-21"}
```

### `aula_connect/post/mark_seen`

Tell Aula the post was seen.

A change, since revision 1. It takes the right `news_seen`. The action `mark_post_seen` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `post_id` | [aula_id](#aula_id) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |
| `notifications_deleted` | integer, at least 0 | yes | How many of Aula's notifications of it went. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/post/mark_seen", "entry_id": "x", "post_id": 1, "request_key": "k1"}
```

### `aula_connect/post/subscribe`

The login's newest posts; read when the first subscription starts, when a notification of a post comes while one is subscribed, or on refresh.

A subscription, since revision 1. It takes the right `news_read`. The action `get_posts` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `posts` | list of [post](#post) | yes |  |

It ends with `{"ended": true}` when the login is unloaded.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/post/subscribe", "entry_id": "x"}
```

### `aula_connect/refresh`

Read a part of the login again now; within ten seconds of a read it answers at once and reads at their end.

A command, since revision 1. The right it takes, by kind: `post`: `news_read`, `album`: `gallery_read`, `thread`: `messages_read`, `contact_group`: `contacts`, `notification`: `unread`.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `kind` | [refresh_kind](#refresh_kind) | yes |  |

**Answer**

An empty object.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/refresh", "entry_id": "x", "kind": "post"}
```

### `aula_connect/request/get`

What became of the change the user sent with a request_key, reading nothing: the outcome is kept `request_kept_seconds` after the call; `age` tells `not_sent` from `forgotten` once nothing is kept.

A command, since revision 1.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `request_key` | [request_key](#request_key) | yes |  |
| `age` | number | yes | Seconds since the user's call, by the wall clock. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `status` | [request_status](#request_status) | yes |  |
| `result` | object or null | yes | Of done: what the change answered. |
| `error` | [error](#error) or null | yes | Of failed: the error the change was answered with, as it was sent. |
| `unsettled_id` | text or null | yes | Of unsettled: the listed change it is, or that held it back. |
| `same` | boolean or null | yes | Of unsettled: whether that change is the same. |
| `change` | [listed_status](#listed_status) or null | yes | Of unsettled: that change's status, or what it was settled as. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |

**Example**

```json
{"id": 1, "type": "aula_connect/request/get", "request_key": "k1", "age": 0}
```

### `aula_connect/sick/check`

How the child is reported sick and whether it can be now, found without sending anything; through Aula the overviews are read first, and through Tabulex the child is looked up.

A command, since revision 1. It takes the right `sick_reports`. The action `check_sick_report` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `route` | [sick_route](#sick_route) | yes |  |
| `sick_report` | [sick_report](#sick_report) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `sick_report_unprepared` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/sick/check", "entry_id": "x", "child_id": 1}
```

### `aula_connect/sick/report`

Report the child sick today, the way Aula offers.

A change, since revision 1. It takes the right `sick_reports`. The action `report_sick` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |
| `route` | [sick_route](#sick_route) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `no_custody` |  |
| `service_validation_error` | `no_sick_route` |  |
| `service_validation_error` | `sick_report_unprepared` |  |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/sick/report", "entry_id": "x", "child_id": 1, "request_key": "k1"}
```

### `aula_connect/sick/undo`

Take back today's sick report.

A change, since revision 1. It takes the right `sick_reports`. The action `undo_sick` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |
| `route` | [sick_route](#sick_route) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `no_custody` |  |
| `service_validation_error` | `sick_report_final` |  |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/sick/undo", "entry_id": "x", "child_id": 1, "request_key": "k1"}
```

### `aula_connect/task/tick`

Tick a task of the weekly plan done or not, kept at home alone; every user ticks.

A command, since revision 1.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `task_id` | text, 1 to 64 characters | yes | The todo item's uid. |
| `date` | [day](#day) | yes |  |
| `done` | boolean | yes |  |

**Answer**

An empty object.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_found` | `task_not_found` | `task_id` |
| `home_assistant_error` | `cannot_connect` | `error` |

**Example**

```json
{"id": 1, "type": "aula_connect/task/tick", "entry_id": "x", "child_id": 1, "task_id": "x", "date": "2026-12-14", "done": true}
```

### `aula_connect/thread/get`

A thread's newest messages; a sensitive thread is never read.

A command, since revision 1. It takes the right `messages_read`. The action `get_thread` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `thread_id` | [aula_id](#aula_id) | yes |  |
| `page` | integer, at least 0 or null | no | The page of thread/list the thread was read on, where known. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `thread` | object | yes |  |
| `thread.id` | [aula_id](#aula_id) | yes |  |
| `thread.subject` | text | yes |  |
| `thread.read` | boolean | yes |  |
| `thread.last_read` | text or null | yes | The id of the newest message an unread thread was read to, a text as a message's id is; null where it is read or none was. |
| `thread.child_ids` | list of [aula_id](#aula_id) | yes | The login's children the thread is about; every child of the login where Aula names none. |
| `messages` | list of object | yes |  |
| `messages[].id` | text | yes | The message's id: a text, as Aula's message ids are, not an integer. |
| `messages[].kind` | [message_kind](#message_kind) | yes |  |
| `messages[].time` | [instant](#instant) | yes |  |
| `messages[].unread` | boolean | yes | Sent after the newest message the guardian read the thread to, in a thread unread by its own read mark; false for a user who may not see what is unread. |
| `messages[].html` | text | yes |  |
| `messages[].from` | object | yes |  |
| `messages[].from.name` | text or null | yes |  |
| `messages[].from.role` | text | yes |  |
| `messages[].from.own` | boolean | yes |  |
| `messages[].from.picture` | text or null | yes | Home Assistant's own address of their picture, signed for the user; null where Aula has none. Since revision 5. |
| `messages[].attachments` | list of object | yes |  |
| `messages[].attachments[].name` | text | yes |  |
| `messages[].attachments[].kind` | [attachment_kind](#attachment_kind) | yes |  |
| `messages[].attachments[].url` | text or null | yes | Aula's link. Null for a document, which opens in Aula alone, for one Aula does not have available, and in an action's response. |
| `messages[].attachments[].thumbnail` | text or null | yes | Aula's link to a smaller picture; null in an action's response. |
| `messages[].attachments[].format` | [attachment_format](#attachment_format) | yes |  |
| `messages[].attachments[].file` | text or null | yes | Home Assistant's own address of the file, signed for the user, which answers a range too. Null for one Aula Connect cannot read: a link elsewhere, a document, which opens in Aula alone, or one Aula does not have available. |
| `messages[].attachments[].preview` | text or null | yes | Home Assistant's own address of a smaller picture, signed for the user; a still for a video. Null where Aula has none. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `not_found` | `thread_not_found` | `thread_id` |
| `not_supported` | `thread_sensitive` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/thread/get", "entry_id": "x", "thread_id": 1}
```

### `aula_connect/thread/list`

A page of the login's threads; it only reads.

A command, since revision 1. It takes the right `messages_read`. The action `get_threads` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `page` | integer, at least 0 | yes | 0 is the newest page, the one thread/subscribe sends. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `threads` | list of [thread](#thread) | yes |  |
| `more` | boolean | yes | Whether Aula has threads further back. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/thread/list", "entry_id": "x", "page": 0}
```

### `aula_connect/thread/mark_read`

Tell Aula the thread was read.

A change, since revision 1. It takes the right `messages_mark_read`. The action `mark_thread_read` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `thread_id` | [aula_id](#aula_id) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |
| `page` | integer, at least 0 or null | no | The page of thread/list the thread was read on, where known. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |
| `changed` | boolean | yes | Whether the mark was sent. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_found` | `thread_not_found` | `thread_id` |
| `not_supported` | `thread_sensitive` |  |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/thread/mark_read", "entry_id": "x", "thread_id": 1, "request_key": "k1"}
```

### `aula_connect/thread/mark_unread`

Tell Aula the thread was not read, as its Mark as unread does.

A change, since revision 1. It takes the right `messages_mark_read`. The action `mark_thread_unread` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `thread_id` | [aula_id](#aula_id) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |
| `page` | integer, at least 0 or null | no | The page of thread/list the thread was read on, where known. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |
| `changed` | boolean | yes | Whether the mark was sent. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_found` | `thread_not_found` | `thread_id` |
| `not_supported` | `thread_sensitive` |  |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/thread/mark_unread", "entry_id": "x", "thread_id": 1, "request_key": "k1"}
```

### `aula_connect/thread/reply`

Reply to everyone in a thread, then mark it read to the reply.

A change, since revision 1. It takes the right `messages_reply`. The action `reply_to_thread` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `thread_id` | [aula_id](#aula_id) | yes |  |
| `text` | text, 1 to 6600 characters | yes | Checked coarsely here; the library's count after escaping is the authority. |
| `request_key` | [request_key](#request_key) | yes |  |
| `child_id` | [aula_id](#aula_id) or null | no | The thread must be about the child, and is remembered for it. |
| `page` | integer, at least 0 or null | no | The page of thread/list the thread was read on, where known. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |
| `read` | boolean | yes | Whether the thread was marked read to the reply after. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `not_found` | `child_not_found` | `child_id` |
| `not_found` | `thread_not_found` | `thread_id` |
| `service_validation_error` | `message_too_long` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/thread/reply", "entry_id": "x", "thread_id": 1, "text": "x", "request_key": "k1"}
```

### `aula_connect/thread/subscribe`

The login's newest threads; read hourly, when a notification of a message comes or goes, and while subscribed once a quarter of an hour old.

A subscription, since revision 1. It takes the right `messages_read`. The action `get_threads` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `threads` | list of [thread](#thread) | yes |  |
| `more` | boolean | yes | Whether Aula has threads further back. |

It ends with `{"ended": true}` when the login is unloaded.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/thread/subscribe", "entry_id": "x"}
```

### `aula_connect/unread/subscribe`

What Aula's notifications leave unread to the login's guardian, by kind, and how many; of the messages, the threads unread by their own read mark.

A subscription, since revision 1. It takes the right `unread`. The action `get_notifications` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `unread` | object | yes | The items unread, by kind. |
| `unread.calendar` | list of [unread_item](#unread_item) | yes |  |
| `unread.schedule` | list of [unread_item](#unread_item) | yes |  |
| `unread.presence` | list of [unread_item](#unread_item) | yes |  |
| `unread.messages` | list of [unread_item](#unread_item) | yes |  |
| `unread.posts` | list of [unread_item](#unread_item) | yes |  |
| `unread.pictures` | list of [unread_item](#unread_item) | yes |  |
| `unread.documents` | list of [unread_item](#unread_item) | yes |  |
| `unread.administration` | list of [unread_item](#unread_item) | yes |  |
| `unread.file_scanning` | list of [unread_item](#unread_item) | yes |  |
| `counts` | object | yes | How many are unread, by kind: the posts once per post, an item naming none not counted; the pictures by the pictures unseen; every other kind per item. |
| `counts.calendar` | integer, at least 0 | yes |  |
| `counts.schedule` | integer, at least 0 | yes |  |
| `counts.presence` | integer, at least 0 | yes |  |
| `counts.messages` | integer, at least 0 | yes |  |
| `counts.posts` | integer, at least 0 | yes |  |
| `counts.pictures` | integer, at least 0 | yes |  |
| `counts.documents` | integer, at least 0 | yes |  |
| `counts.administration` | integer, at least 0 | yes |  |
| `counts.file_scanning` | integer, at least 0 | yes |  |

It ends with `{"ended": true}` when the login is unloaded.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/unread/subscribe", "entry_id": "x"}
```

### `aula_connect/unsettled/check`

Read back whether a listed change was done, sending nothing.

A command, since revision 1. The action `check_change` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `unsettled_id` | text, at most 64 characters | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `result` | [listed_status](#listed_status) | yes |  |
| `found` | list of object | yes |  |
| `found[].child_id` | [aula_id](#aula_id) | yes |  |
| `found[].status` | [found_status](#found_status) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `unsettled_not_found` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/unsettled/check", "unsettled_id": "x"}
```

### `aula_connect/unsettled/subscribe`

The changes of the user's logins not yet known done or not, being sent, or just settled; it never ends.

A subscription, since revision 1.

**Request**

An empty object.

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `changes` | list of [listed_change](#listed_change) | yes |  |

It never ends.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |

**Example**

```json
{"id": 1, "type": "aula_connect/unsettled/subscribe"}
```

### `aula_connect/vacation/create`

Register a vacation for the children.

A change, since revision 1. It takes the right `vacations`. The action `add_vacation` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_ids` | list of [aula_id](#aula_id), 1 to 20 items | yes | The children, by Aula's ids; all of one login. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded: a one-day vacation ends the day after. After `start`, which is today or later, and at most a year and a day after it (`vacation_years`), a year after the 29th of February being the 28th; else `vacation_period`. |
| `request_key` | [request_key](#request_key) | yes |  |
| `comment` | text, at most 250 characters or null | no | The comment sent with it; null or left out for none. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `service_validation_error` | `vacation_period` | `reason` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/vacation/create", "entry_id": "x", "child_ids": [1], "start": "2026-12-14", "end": "2026-12-21", "request_key": "k1"}
```

### `aula_connect/vacation/delete`

Delete a vacation.

A change, since revision 1. It takes the right `vacations`. The action `delete_vacation` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `vacation_id` | [aula_id](#aula_id) | yes |  |
| `request_key` | [request_key](#request_key) | yes |  |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_found` | `vacation_not_found` | `vacation_id` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/vacation/delete", "entry_id": "x", "vacation_id": 1, "request_key": "k1"}
```

### `aula_connect/vacation/list`

The child's vacations: those registered, and each run of a vacation request's days answered not coming that no registration covers.

A command, since revision 1. The action `get_vacations` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `vacations` | list of [vacation](#vacation) | yes | In order of start. |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/vacation/list", "entry_id": "x", "child_id": 1}
```

### `aula_connect/vacation_request/answer`

Answer a vacation request, day by day.

A change, since revision 1. It takes the right `vacation_requests`. The action `answer_vacation_request` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `vacation_request_id` | [aula_id](#aula_id) | yes |  |
| `days` | list of object, 1 to 62 items | yes |  |
| `days[].date` | [day](#day) | yes |  |
| `days[].is_coming` | boolean | yes |  |
| `days[].entry` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `days[].exit` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `request_key` | [request_key](#request_key) | yes |  |
| `comment` | text, at most 1000 characters or null | no | The comment sent with the answer; null or left out for none. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `after_error` | [after_error](#after_error) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `not_allowed` | `right_missing` | `right` |
| `service_validation_error` | `invalid_request` | `reason` |
| `not_found` | `vacation_request_not_found` | `vacation_request_id` |
| `service_validation_error` | `vacation_request_day_locked` | `date`, `reason` |
| `service_validation_error` | `vacation_request_day_unanswered` | `date` |
| `service_validation_error` | `vacation_request_times_missing` | `date` |
| `service_validation_error` | `plan_times_order` | `first`, `then`, `date` |
| `service_validation_error` | `plan_outside_hours` | `open`, `close`, `field`, `date` |
| `not_sent` | `not_sent` | `error` |
| `not_sent` | `not_written` | `error` |
| `not_done` | `not_done` |  |
| `outcome_unknown` | `outcome_unknown` | `unsettled_id` |
| `unsettled` | `unsettled` | `unsettled_id`, `same` |
| `request_conflict` | `request_conflict` |  |
| `in_progress` | `in_progress` |  |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/vacation_request/answer", "entry_id": "x", "child_id": 1, "vacation_request_id": 1, "days": [{"date": "2026-12-14", "is_coming": true}], "request_key": "k1"}
```

### `aula_connect/vacation_request/list`

The child's vacation requests as last read, each with its days read now.

A command, since revision 1. The action `get_vacation_requests` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |

**Answer**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `vacation_requests` | list of object | yes |  |
| `vacation_requests[].id` | [aula_id](#aula_id) | yes |  |
| `vacation_requests[].title` | text | yes |  |
| `vacation_requests[].start` | [day](#day) | yes |  |
| `vacation_requests[].end` | [day](#day) | yes | Excluded. |
| `vacation_requests[].deadline` | [day](#day) or null | yes |  |
| `vacation_requests[].deadline_passed` | boolean | yes |  |
| `vacation_requests[].missing_answer` | boolean | yes | Whether the institution still waits for an answer. |
| `vacation_requests[].can_answer` | boolean | yes | Whether the guardian may answer it now: Aula lets it be edited, the guardian has custody of the child or extended access, and its deadline is not passed by a day. |
| `vacation_requests[].note` | text or null | yes |  |
| `vacation_requests[].times_required` | boolean | yes |  |
| `vacation_requests[].days` | list of object | yes |  |
| `vacation_requests[].days[].date` | [day](#day) | yes |  |
| `vacation_requests[].days[].is_coming` | boolean or null | yes |  |
| `vacation_requests[].days[].entry` | [time_of_day](#time_of_day) or null | yes |  |
| `vacation_requests[].days[].exit` | [time_of_day](#time_of_day) or null | yes |  |
| `vacation_requests[].days[].locked` | [request_day_locked](#request_day_locked) or null | yes | Why the day cannot be answered; null where it can. |
| `vacation_requests[].days[].bounds` | object | yes | The times a day's answer is held to, both included: the institution's specific hours of the day, else its general hours, else 05:00 to 23:59. |
| `vacation_requests[].days[].bounds.earliest` | [time_of_day](#time_of_day) | yes |  |
| `vacation_requests[].days[].bounds.latest` | [time_of_day](#time_of_day) | yes |  |

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `home_assistant_error` | `cannot_connect` | `error` |
| `home_assistant_error` | `login_expired` |  |

**Example**

```json
{"id": 1, "type": "aula_connect/vacation_request/list", "entry_id": "x", "child_id": 1}
```

### `aula_connect/week/subscribe`

A child's days: lessons, events, the weekly plan's tasks, birthdays and what is brought; sent anew when Aula is read anew for the child, or what is brought or ticked changes.

A subscription, since revision 1.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded; at most week_days after start. |

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes |  |
| `weeks` | list of object | yes | Each week the range meets, in order, with its weekly plan. Without one, there are no tasks or birthdays. |
| `weeks[].start` | [day](#day) | yes | The week's Monday. |
| `weeks[].plan` | [week_plan_status](#week_plan_status) or null | yes | Null where the weekly plans could not be read. |
| `lessons` | list of object or null | yes | Null where they could not be read. |
| `lessons[].id` | [aula_id](#aula_id) | yes |  |
| `lessons[].start` | [instant](#instant) | yes |  |
| `lessons[].end` | [instant](#instant) | yes |  |
| `lessons[].title` | text | yes |  |
| `lessons[].subject_key` | text | yes | The key of its subject, the same for each of the subject's names and abbreviations. |
| `lessons[].teachers` | list of text | yes | Full names. |
| `lessons[].location` | text or null | yes |  |
| `lessons[].status` | [lesson_status](#lesson_status) | yes |  |
| `lessons[].held` | boolean or null | yes | False only where it is cancelled; null for a status Aula Connect does not know. |
| `lessons[].support` | boolean | yes | A second teacher in another lesson ("2 lærere"), held at the time of it. |
| `events` | list of object or null | yes | Null where they could not be read. |
| `events[].id` | [aula_id](#aula_id) | yes |  |
| `events[].start` | [day](#day) or [instant](#instant) | yes |  |
| `events[].end` | [day](#day) or [instant](#instant) | yes | Excluded. |
| `events[].all_day` | boolean | yes |  |
| `events[].title` | text | yes |  |
| `events[].type` | [calendar_event_type](#calendar_event_type) | yes |  |
| `events[].location` | text or null | yes |  |
| `events[].occurrence` | [day](#day) or null | yes | The local day of its start where Aula marks it repeating; a repeating event is listed once for each of its times. |
| `tasks` | list of object or null | yes | Null where they could not be read. |
| `tasks[].id` | text | yes | The todo item's uid. |
| `tasks[].date` | [day](#day) | yes |  |
| `tasks[].type` | [task_type](#task_type) | yes |  |
| `tasks[].title` | text or null | yes |  |
| `tasks[].content` | text or null | yes |  |
| `tasks[].subject` | text or null | yes |  |
| `tasks[].subject_key` | text or null | yes | The key of its subject, as a lesson's; null without one. |
| `tasks[].group` | text or null | yes |  |
| `tasks[].author` | text or null | yes |  |
| `tasks[].done` | boolean | yes | Whether the family ticked it done. |
| `birthdays` | list of object or null | yes | Null where they could not be read. |
| `birthdays[].date` | [day](#day) | yes |  |
| `birthdays[].name` | text | yes |  |
| `pack` | map of text to list of [pack_item](#pack_item) or null | yes | What the child brings, by day; null where the lessons could not be read. |
| `changes` | list of [pack_change](#pack_change) | yes | Every change that can apply to the child in the range. |
| `things` | list of object | yes | The standard's things in order, each with its own icon. |
| `things[].name` | text | yes |  |
| `things[].key` | text | yes | The key the thing is known by. |
| `things[].icon` | text or null | yes | The thing's own icon; null for none. |
| `things[].icon_settable` | boolean | yes | Whether a change bringing it carries its icon: false for a thing of the standard, whose icon only `aula_connect/pack/thing/update` sets. |
| `used` | list of object | yes | The things the child's changes brought that the standard does not have, newest first, each with the icon it was last brought with. |
| `used[].name` | text | yes |  |
| `used[].key` | text | yes | The key the thing is known by. |
| `used[].icon` | text or null | yes | The thing's own icon; null for none. |
| `used[].icon_settable` | boolean | yes | Whether a change bringing it carries its icon: false for a thing of the standard, whose icon only `aula_connect/pack/thing/update` sets. |
| `used[].last_used` | [day](#day) | yes | The local day the last change bringing it was made. |

It ends with `{"ended": true}` when the login is unloaded, or when the child's device is disabled.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `invalid_format` | `invalid_period` | `days` |

**Example**

```json
{"id": 1, "type": "aula_connect/week/subscribe", "entry_id": "x", "child_id": 1, "start": "2026-12-14", "end": "2026-12-21"}
```

### `aula_connect/day/subscribe`

The facts of each of a child's dates in the range, weekends included, past, today or ahead; sent anew each time one changes, and at the institutions' midnight. The plans, hours, closed days and vacations of the range's weeks are read while subscribed, once a quarter of an hour old, and its calendar with them; the hours and calendar beyond the dates asked for are read, once a day, as far as a run of days off holding a weekday reaches, at most nine weeks beyond them; a read that fails leaves the facts as the last good read made them, null where there was none.

A subscription, since revision 1. The action `get_days` does the same.

**Request**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `entry_id` | text, at most 64 characters | yes | The login, by its config entry's id. |
| `child_id` | [aula_id](#aula_id) | yes | The child, by Aula's id of it. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded; at most day_days after start. |

**Answer**: `null`, then the events.

**Event**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes |  |
| `days` | list of [child_day](#child_day) | yes | Every date of the range, in order. |

It ends with `{"ended": true}` when the login is unloaded, or when the child's device is disabled.

**Errors**

| Code | Translation key | Placeholders |
| --- | --- | --- |
| `not_found` | `entry_not_loaded` |  |
| `not_found` | `child_not_found` | `child_id` |
| `invalid_format` | `invalid_period` | `days` |

**Example**

```json
{"id": 1, "type": "aula_connect/day/subscribe", "entry_id": "x", "child_id": 1, "start": "2026-12-14", "end": "2026-12-21"}
```

## Types

### aula_id

An id of Aula's: a JSON integer, at least 1, never a boolean or a text. A message's id is the one exception: a text, as Aula's are.

integer, at least 1.

### day

A day, YYYY-MM-DD.

text (date).

### time_of_day

A time of day, HH:MM, in the institution's local time.

text matching `^([01]\d|2[0-3]):[0-5]\d$`.

### time_of_day_request

A time of day as a request sends it, HH:MM or HH:MM:SS, in the institution's local time.

text matching `^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$`.

### instant

An instant, RFC 3339 with an offset.

text (date-time).

### request_key

A client's key of one user intent, new for every act, of the Home Assistant user sending it alone: two users' keys never meet. The outcome of the change sent with it is kept `request_kept_seconds`, a day: the same key sent again with the same command and arguments answers as the first did, done, refused or failed alike, and sends nothing again, so a retry that is to send anew takes a new key. Arguments are the same where they are after a field null or at its default is left out, at any depth. The key sent with another command or other arguments is refused with `request_conflict`, and while the first is still made ready, with `in_progress`. `aula_connect/request/get` tells the outcome.

text, 1 to 64 characters.

### after_error

Whether Aula answered with an error and the change was then found done.

boolean.

### ended

Sent once when a subscription about one login ends; nothing follows it.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `ended` | `true` | yes |  |

### sick_route

Where a sick report goes: Aula's presence module, Tabulex, or nowhere.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`aula`, `tabulex`, `none`, `unknown`

### task_type

What a weekly plan's item is: a task, such as homework, or a comment.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`task`, `comment`, `unknown`

### lesson_status

Aula's status of a lesson. Only `cancelled` is not held: it is the only one Aula's web app draws as a deleted lesson.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`normal`, `substitute`, `cancelled`, `absent`, `to_be_deleted`, `will_be_updated`, `unknown`

### calendar_event_type

What kind of event Aula's calendar holds; `other` is Aula's own kind.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`lesson`, `event`, `holiday`, `presence_holiday`, `birthday`, `other`, `excursion`, `school_home_meeting`, `parental_meeting`, `performance_meeting`, `vacation_registration`, `unknown`

### event_type

Aula's kind of notification, in snake case.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`new_message_private_inbox`, `new_message_common_inbox`, `new_sensitive_message_private_inbox`, `new_sensitive_message_common_inbox`, `added_to_common_inbox`, `removed_from_common_inbox`, `invited_to_event_no_response_required`, `invited_to_event_response_required`, `substitute_added`, `lesson_note_changed`, `invited_to_repeating_event`, `event_changed_no_response_required`, `event_changed_response_required`, `event_cancelled_no_reason`, `invited_to_parental_meeting`, `invited_to_school_home_meeting`, `invited_to_performance_meeting`, `granted_rights_for_other_calendar`, `removed_rights_for_others_calendar`, `lost_room_because_of_external_scheduling`, `someone_else_responded_to_event`, `someone_else_removed_your_response_to_event`, `post_shared_with_me`, `post_was_removed_from_group_by_admin`, `post_was_deleted`, `dashboard_was_updated`, `album_shared`, `new_media`, `media_added_to_album`, `tagged_in_media`, `new_common_file`, `updated_sharing_common_file`, `new_or_updated_common_file`, `new_or_updated_secure_document`, `vacation_response_required`, `vacation_request_cancelled_no_reason`, `post_was_reported`, `media_was_reported`, `comment_was_reported`, `event_cancelled_by_someone_else`, `event_changed_by_someone_else`, `widget_notification`, `invited_to_exception_event`, `invited_to_single_occurrence_of_event`, `single_occurrence_event_cancelled_no_reason`, `invited_to_survey`, `deletion_rules_info`, `resource_reservation_declined`, `general_information_sent`, `new_post_comment`, `file_scan_failed_post`, `file_scan_failed_event`, `file_scan_failed_event_occurrence_exception`, `file_scan_failed_private_inbox_message`, `file_scan_failed_otp_inbox_message`, `file_scan_failed_common_inbox_message`, `file_scan_failed_internal_secure_document`, `file_scan_failed_external_secure_file`, `file_scan_failed_album`, `file_scan_failed_profile_picture`, `file_scan_failed_common_file`, `failed_esdh_export`, `unknown`

### unread_kind

A part of Aula whose notifications tell what is unread; Aula's Gallery and Album are one.

An open enum: it may gain values.

`calendar`, `schedule`, `presence`, `messages`, `posts`, `pictures`, `documents`, `administration`, `file_scanning`

### right

What a user may do through a login; reading the children's days takes none.

An open enum: it may gain values.

`unread`, `news_read`, `news_seen`, `gallery_read`, `gallery_seen`, `messages_read`, `messages_mark_read`, `messages_reply`, `contacts`, `sick_reports`, `vacations`, `vacation_requests`, `presence_plans`, `event_answers`, `clear_notifications`, `pack_changes`

### locked

Why a day cannot be planned; never the kind of day.

An open enum: it may gain values.

`past`, `weekend`, `vacation`, `closed`, `too_far`, `unsupported`, `no_custody`

### event_answer_read

The guardian's answer to an invitation, as Aula has it.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`waiting`, `accepted`, `declined`, `tentative`, `blocked`, `unknown`

### request_status

What became of a request_key's change: `preparing`, it is being made ready and is not sent yet, so ask again; `not_sent`, nothing is kept of the key and the call is younger than what is kept, so nothing was sent; `forgotten`, nothing is kept of it and the call is older than what is kept, so it cannot be told; `done`, with what it answered; `failed`, with the error it was answered with; `unsettled`, with the listed change it is, or that held it back, until that is settled.

An open enum: it may gain values.

`preparing`, `not_sent`, `forgotten`, `done`, `failed`, `unsettled`

### listed_status

Where a listed change is.

An open enum: it may gain values.

`sending`, `unknown`, `checking`, `done`, `not_done`

### change_group

What a listed change alters; two changes clash where their groups meet.

An open enum: it may gain values.

`album`, `answer`, `meeting`, `notifications`, `pickup`, `plan`, `post`, `read`, `reply`, `request`, `sick`, `vacation`

### found_status

What reading back found of one child's part of a change.

An open enum: it may gain values.

`done`, `not_done`

### message_kind

What a message in a thread is.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`message`, `message_edited`, `message_deleted`, `auto_reply`, `recipients_added`, `recipients_removed`, `unknown`

### attachment_format

What an attachment can be shown as; `file` can only be saved, or opened where it is.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`picture`, `video`, `sound`, `pdf`, `file`, `unknown`

### attachment_kind

What is attached to a message.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`file`, `media`, `link`, `document`, `unknown`

### event_answer

An answer to an invitation a client sends.

A closed enum: a client sends it.

`accepted`, `declined`

### repeat

How a plan repeats from its day.

A closed enum: a client sends it.

`never`, `weekly`, `every_2_weeks`

### exit_type

How a child goes home.

A closed enum: a client sends it.

`picked_up_by`, `self_decider`, `send_home`, `go_home_with`

### pack_change_kind

What a change to what is brought does.

A closed enum: a client sends it.

`replace`, `add`, `remove`

### where_kind

The part of what is brought a change changes: what a thing holds, what a subject brings, or the day itself.

A closed enum: a client sends it.

`thing`, `subject`, `day`

### refresh_kind

What refresh reads again.

A closed enum: a client sends it.

`post`, `album`, `thread`, `contact_group`, `notification`

### notification_clear_kind

The kind whose part of Aula notification/clear clears.

A closed enum: a client sends it.

`calendar`, `schedule`, `presence`, `messages`, `posts`, `pictures`, `documents`, `administration`, `file_scanning`

### error

An error the integration sends, always with its translation.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `code` | text | yes | A coarse class of the error, meaningful on the websocket only. |
| `message` | text | yes | The error in English, for logs; never shown as it is. |
| `translation_key` | text | yes | The stable identifier of the error, on the websocket and through the actions alike. |
| `translation_domain` | `"aula_connect"` | yes |  |
| `translation_placeholders` | map of text to text or null | yes | The values the translation names, each a text, as the contract's `placeholders` lists them for the key; null where it names none. |

### core_error

An error Home Assistant sends by itself, without a translation; worded by its code.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `code` | one of `unknown_command`, `invalid_format`, `unauthorized`, `timeout`, `unknown_error`, `id_reuse` | yes |  |
| `message` | text | yes |  |

### thread

A thread of messages, the same wherever it is sent.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `id` | [aula_id](#aula_id) | yes |  |
| `subject` | text or null | yes | Null in an unread item told to a user who may not read the messages. |
| `time` | [instant](#instant) | yes | When the thread's newest message was sent, or it was started. |
| `text` | text or null | yes | The newest message's HTML; null for a thread marked sensitive, or for a user who may not read the messages. |
| `read` | boolean | yes | By the thread's own read mark; true for a user who may not see what is unread. |
| `sensitive` | boolean | yes | Marked sensitive: read in Aula alone. |
| `child_ids` | list of [aula_id](#aula_id) | yes | The login's children the thread is about: every child of the login where Aula names none, and none where it names only others. |
| `started_by` | text or null | yes | The name of who started it; null in an unread item told to a user who may not read the messages. |
| `can_reply` | boolean | yes |  |
| `participants` | list of text | yes | The names of the staff in it; none in an unread item told to a user who may not read the messages. |

### pack_item

A thing a child brings on a day.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `name` | text | yes |  |
| `key` | text | yes | The key the thing is known by: its name in lower case, without the spaces around it. |
| `icon` | text or null | yes |  |
| `subject` | text or null | yes | The lesson's title it is brought for; null for the day itself. |
| `subject_key` | text or null | yes | The key of the subject it is brought for, the same for each of the subject's names and abbreviations; null for the day itself. |
| `contents` | list of object | yes | What it holds for the child. |
| `contents[].name` | text | yes |  |
| `contents[].icon` | text or null | yes |  |
| `changed` | boolean | yes | Whether a change made it what it is. |
| `change_ids` | list of text | yes | The ids of the changes of the day that touch it: that bring it, or change what it holds. |
| `packed` | boolean | yes | Whether the family ticked it packed that day. |

### pack_change_request

A change to what is brought, as a client sends it.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `kind` | [pack_change_kind](#pack_change_kind) | yes |  |
| `where` | object | yes |  |
| `where.kind` | [where_kind](#where_kind) | yes |  |
| `where.name` | text, at most 200 characters or null | no | The subject's name, for a change of a subject; null for the day. |
| `thing` | text, at most 200 characters or null | no | The thing brought; null for a removal. |
| `replaces` | text, at most 200 characters or null | no | The thing it replaces or removes; null for an addition. |
| `icon` | text matching `^mdi:`, at most 100 characters or null | no | An mdi: icon for a thing typed; null for none, for a thing of the standard and for a removal. |

### pack_change

A change to what is brought, as it is kept.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `id` | text | yes | An opaque key. |
| `child_ids` | list of [aula_id](#aula_id) | yes |  |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) or null | yes | The first day it no longer applies; null until further notice. |
| `until` | [day](#day) or null | yes | The first day it no longer applies, by its own end or where a later change of the same thing takes over; null while it applies until further notice. |
| `kind` | [pack_change_kind](#pack_change_kind) | yes |  |
| `where` | object | yes |  |
| `where.kind` | [where_kind](#where_kind) | yes |  |
| `where.name` | text or null | yes |  |
| `thing` | text or null | yes |  |
| `thing_key` | text or null | yes | The key of `thing`; null for a removal. |
| `replaces` | text or null | yes |  |
| `replaces_key` | text or null | yes | The key of `replaces`; null for an addition. |
| `icon` | text or null | yes |  |
| `author` | text or null | yes | The user who made it; null for an automation. |
| `created` | [instant](#instant) | yes |  |

### booked

A meeting's time booked for a child.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `start` | [instant](#instant) | yes |  |
| `end` | [instant](#instant) | yes |  |
| `location` | text or null | yes |  |

### event_detail

What Aula tells of one event alone, as it concerns the guardian.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `id` | [aula_id](#aula_id) | yes |  |
| `title` | text | yes |  |
| `type` | [calendar_event_type](#calendar_event_type) | yes |  |
| `all_day` | boolean | yes |  |
| `start` | [day](#day) or [instant](#instant) | yes | A day for an all-day event, else an instant. |
| `end` | [day](#day) or [instant](#instant) | yes | Excluded: the day after the last for an all-day event. |
| `description` | text or null | yes | HTML. |
| `location` | text or null | yes |  |
| `institution_name` | text or null | yes |  |
| `creator` | [creator](#creator) or null | yes | Null where Aula names none, and where its role is a guardian's or a child's, whose name is not shown. |
| `co_organizers` | list of text | yes |  |
| `invited_groups` | list of text | yes |  |
| `invited_count` | integer, at least 0 | yes |  |
| `answered_count` | integer, at least 0 | yes |  |
| `response_required` | boolean | yes |  |
| `deadline` | [instant](#instant) or null | yes |  |
| `deadline_passed` | boolean | yes |  |
| `overdue` | boolean | yes | Whether Aula says its deadline has passed while the guardian is still asked: for an invitation, with no answer; for a meeting the guardian books in, with a child invited that has no time booked. |
| `answer` | [event_answer_read](#event_answer_read) or null | yes | The guardian's answer: `waiting` wherever Aula asks the guardian and has no answer; null where the guardian is not asked. |
| `answered_at` | [instant](#instant) or null | yes |  |
| `answered` | boolean | yes | Whether the guardian's answer is `accepted` or `declined`. |
| `can_answer` | boolean | yes | Whether the guardian may answer it now. |
| `awaits_answer` | boolean | yes | Whether the guardian may answer it now and has not: `can_answer`, and the answer `waiting`. |
| `answer_options` | list of [event_answer](#event_answer) | yes |  |
| `participants` | object or null | yes | How many may come and have said they come; null where Aula does not ask. |
| `participants.max` | integer, at least 0 or null | yes |  |
| `participants.taken` | integer, at least 0 or null | yes |  |
| `participants.max_answer` | integer, at least 0 or null | yes | The most adults and children together the guardian's answer may say come: the room left, the guardian's own acceptance counted back; null without a limit. |
| `participants.adult_count` | integer, at least 0 or null | yes |  |
| `participants.child_count` | integer, at least 0 or null | yes |  |
| `series` | object or null | yes | Null for an event that does not repeat. |
| `series.occurrence` | [day](#day) | yes |  |
| `series.can_answer_series` | boolean | yes | Whether the invitation may be answered for every occurrence at once, by an answer sent without `occurrence`; else each occurrence is answered alone. |
| `meeting` | object or null | yes | Null for an event that is no meeting. |
| `meeting.can_book` | boolean | yes | False without a child asked for. |
| `meeting.per_time` | integer, at least 0 or null | yes |  |
| `meeting.times` | list of object | yes |  |
| `meeting.times[].slot_id` | [aula_id](#aula_id) | yes |  |
| `meeting.times[].index` | integer, at least 0 | yes |  |
| `meeting.times[].start` | [instant](#instant) | yes |  |
| `meeting.times[].end` | [instant](#instant) | yes |  |
| `meeting.times[].location` | text or null | yes |  |
| `meeting.times[].free` | integer, at least 0 | yes | How many more can book the time: the room for each time, less those booked and blocked. |
| `meeting.times[].blocked` | boolean | yes |  |
| `meeting.times[].own` | boolean | yes | Booked for the child asked for. |
| `meeting.times[].bookable` | boolean | yes | Whether the guardian may book it for the child asked for now: `can_book`, and it has room, is not blocked and is not the child's own; false where no child is asked. |
| `booked` | [booked](#booked) or null | yes | The time booked for the child asked for. |
| `children` | list of object | yes | The login's children Aula lists among the invited. |
| `children[].child_id` | [aula_id](#aula_id) | yes |  |
| `children[].booked` | [booked](#booked) or null | yes |  |
| `children[].needs_booking` | boolean | yes | Whether the guardian may still book a time for the child and none is booked: a meeting, not deleted and its deadline not passed, to which the guardian is invited, not as a child. |
| `attachment_count` | integer, at least 0 | yes |  |
| `private` | boolean | yes |  |
| `deleted` | boolean | yes |  |

### unread_item

An item Aula's notifications leave unread, with Aula's ids of what it is about, each null or empty where none is told.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `key` | text | yes | An opaque key: what the item's badge and alert share. |
| `event_type` | [event_type](#event_type) or null | yes |  |
| `child_id` | [aula_id](#aula_id) or null | yes |  |
| `event_id` | [aula_id](#aula_id) or null | yes |  |
| `vacation_request_id` | [aula_id](#aula_id) or null | yes | The vacation request's id, as `aula_connect/vacation_request/list` gives it; null where the item is about none. |
| `post_id` | [aula_id](#aula_id) or null | yes |  |
| `thread_id` | [aula_id](#aula_id) or null | yes |  |
| `album_id` | [aula_id](#aula_id) or null | yes |  |
| `media_ids` | list of [aula_id](#aula_id) | yes |  |
| `common_file_id` | [aula_id](#aula_id) or null | yes |  |
| `document_id` | [aula_id](#aula_id) or null | yes |  |

### post

A post of the news feed.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `id` | [aula_id](#aula_id) | yes |  |
| `title` | text | yes |  |
| `html` | text | yes |  |
| `time` | [instant](#instant) | yes |  |
| `unread` | boolean | yes | While Aula has a badge of it, and only for a user who may see what is unread. |
| `important` | boolean | yes |  |
| `important_start` | [day](#day) or null | yes |  |
| `important_end` | [day](#day) or null | yes | Excluded. |
| `author` | text or null | yes |  |
| `author_picture` | text or null | yes | Home Assistant's own address of the author's picture, signed for the user; null where Aula has none. Since revision 5. |
| `institution_name` | text or null | yes |  |
| `groups` | list of text | yes |  |
| `comment_count` | integer, at least 0 | yes |  |
| `attachments` | list of object | yes |  |
| `attachments[].name` | text | yes |  |
| `attachments[].url` | text or null | yes | Aula's link; null in an action's response. |
| `attachments[].thumbnail` | text or null | yes | Aula's link to a smaller picture; null in an action's response. |
| `attachments[].media` | boolean | yes |  |
| `attachments[].format` | [attachment_format](#attachment_format) | yes |  |
| `attachments[].file` | text or null | yes | Home Assistant's own address of the file, signed for the user, which answers a range too. Null for one Aula Connect cannot read: a link elsewhere, or one Aula does not have available. |
| `attachments[].preview` | text or null | yes | Home Assistant's own address of a smaller picture, signed for the user; a still for a video. Null where Aula has none. |
| `child_ids` | list of [aula_id](#aula_id) | yes | The login's children Aula relates it to; every child of the login where Aula names none. |

### album

An album of the gallery.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `id` | [aula_id](#aula_id) | yes |  |
| `title` | text | yes |  |
| `description` | text or null | yes |  |
| `time` | [instant](#instant) or null | yes |  |
| `creator` | [creator](#creator) or null | yes |  |
| `creator_picture` | text or null | yes | Home Assistant's own address of its creator's picture, signed for the user; null where Aula has none. Since revision 5. |
| `thumbnails` | list of text | yes |  |
| `unseen_count` | integer, at least 0 | yes | How many of its pictures Aula has a badge of. |

### media

A picture or a video.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `id` | [aula_id](#aula_id) | yes |  |
| `video` | boolean | yes |  |
| `title` | text or null | yes |  |
| `description` | text or null | yes |  |
| `time` | [instant](#instant) or null | yes |  |
| `thumbnail` | text or null | yes |  |
| `large` | text or null | yes |  |
| `url` | text or null | yes | Home Assistant's own address, signed for the user; a video's is Aula's link, and null in an action's response. |
| `by` | text or null | yes |  |
| `tagged` | list of text | yes | The names of every child tagged. |
| `child_ids` | list of [aula_id](#aula_id) | yes | The login's children tagged. |
| `unseen` | boolean | yes |  |
| `file` | text or null | yes | Home Assistant's own address of the file, signed for the user, a video's too, which answers a range. Null where Aula has none. |

### listed_change

A change sent to Aula that is not yet known done or not, or has just settled.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `id` | text | yes | An opaque key, the unsettled_id. |
| `command` | text | yes | The command, without aula_connect/. |
| `groups` | list of [change_group](#change_group) | yes |  |
| `entry_id` | text | yes |  |
| `status` | [listed_status](#listed_status) | yes |  |
| `sent` | [instant](#instant) | yes |  |
| `about` | object | yes |  |
| `about.start` | [day](#day) or null | yes |  |
| `about.end` | [day](#day) or null | yes | Excluded; null for no end. |
| `about.repeat` | [repeat](#repeat) or null | yes |  |
| `about.days` | list of [day](#day) | yes | Of a change of a child's times: the dates it covers within `plan_days` days from `start`, a series on each date it repeats on; none for any other change. |
| `about.event_id` | [aula_id](#aula_id) or null | yes |  |
| `about.occurrence` | [day](#day) or null | yes |  |
| `about.thread_id` | [aula_id](#aula_id) or null | yes |  |
| `about.post_id` | [aula_id](#aula_id) or null | yes |  |
| `about.album_id` | [aula_id](#aula_id) or null | yes |  |
| `about.vacation_request_id` | [aula_id](#aula_id) or null | yes |  |
| `about.kind` | [notification_clear_kind](#notification_clear_kind) or null | yes |  |
| `fingerprint` | text | yes | Equal for two listed changes that do the same in Aula; opaque. |
| `child_ids` | list of [aula_id](#aula_id) | yes | None for a change of the login's own. |
| `found` | list of object | yes |  |
| `found[].child_id` | [aula_id](#aula_id) | yes |  |
| `found[].status` | [found_status](#found_status) | yes |  |
| `title` | text or null | yes |  |
| `comment` | text or null | yes |  |
| `text` | text or null | yes |  |
| `untold` | list of one of `title`, `comment`, `text` | yes | The fields not told to this user. |

### creator

Who made something in Aula.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `name` | text | yes |  |
| `role` | text or null | yes | Their role in Aula, as Aula names it; null where it is not told. |

### deprecation

Something to be removed with the next major API, kept meanwhile.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `kind` | one of `command`, `field`, `action`, `entity`, `attribute` | yes | What is deprecated. |
| `name` | text | yes | Its name: a command's or an action's in full, an entity's id pattern, or for a field or an attribute, its owner's name, `#` and the field's path. |
| `since` | integer, at least 1 | yes | The revision of the API it was deprecated in. |

### attribute_time

A time of day as a state attribute holds it, HH:MM:SS, in the institution's local time.

text matching `^([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?$`.

### day_kind

What the date is for the child: the child's vacation; lessons held; the institution closed; the institution open without lessons; a weekend; a holiday in the calendar; a weekday without lessons, a lesson after it in the calendar; a weekday the child has no timetable or hours for. `unknown` where an input holds a value Aula Connect does not know.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`vacation`, `school`, `closed`, `open`, `weekend`, `holiday`, `no_school`, `weekday`, `unknown`

### presence_state

The child's presence on the date: expected on a date ahead or before arriving; did not come once the institution closed; in care; gone home; sick, absent or on vacation; off on a day it does not attend; not registered where Aula does not register its presence. `unknown` for a status Aula Connect does not know.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`upcoming`, `not_arrived`, `did_not_come`, `present`, `sleeping`, `field_trip`, `spare_time_activity`, `physical_placement`, `gone`, `sick`, `absent`, `vacation`, `off`, `not_registered`, `unknown`

### presence_phase

The phase of the presence state.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`expected`, `in_care`, `gone`, `not_coming`, `none`, `unknown`

### hours_kind

Aula's kind of opening hours for the date: its general hours, changed hours for the date, or its placeholder, which carries no times.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`general`, `specific`, `default`, `unknown`

### closure_reason

What closes the institution: one of Aula's closed days, a named period; or an opening-hours day of Aula's kind closed day.

An open enum: it may gain values.

`closed_period`, `closed_day`

### vacation_source

Where a vacation comes from: the family's registration, or the days of a vacation request answered not coming.

An open enum: it may gain values.

`registered`, `request`

### person_kind

Whom a way home names: a guardian of the child, a name saved to fetch it, or a child it goes home with.

An open enum: it may gain values.

`guardian`, `pickup_name`, `child`

### sick_report_block

Why the child cannot be reported sick now.

An open enum: it may gain values.

`no_route`, `no_custody`, `already_reported`, `child_not_found`, `other_institution`

### exit_type_read

A way home as read from Aula; `exit_type` is the one a plan is saved with.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`picked_up_by`, `self_decider`, `send_home`, `go_home_with`, `unknown`

### repeat_read

A plan's repeat as read from Aula; `repeat` is the one a plan is saved with.

An open enum: it may gain values. A value Aula Connect does not know is sent as `unknown`.

`never`, `weekly`, `every_2_weeks`, `unknown`

### week_parity

Aula's label of a series repeating every 2 weeks: the ISO week number of its start, even or odd.

An open enum: it may gain values.

`even`, `odd`

### institution_day

The child's institution on a date.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `open` | boolean or null | yes | False where a closure covers the date, whatever hours Aula lists; true for general or specific hours; null otherwise. |
| `hours` | object or null | yes | Null where Aula lists no hours for the date, and where a closure covers it; the default kind carries no times. |
| `hours.open` | [time_of_day](#time_of_day) or null | yes |  |
| `hours.close` | [time_of_day](#time_of_day) or null | yes |  |
| `hours.kind` | [hours_kind](#hours_kind) | yes |  |
| `closure` | object or null | yes | What closes the institution on the date; a closed day has no name, start or end. |
| `closure.reason` | [closure_reason](#closure_reason) | yes |  |
| `closure.name` | text or null | yes |  |
| `closure.start` | [day](#day) or null | yes |  |
| `closure.end` | [day](#day) or null | yes | Excluded. |

### person

Whom a way home names.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `text` | text | yes | Aula's text as it is. |
| `name` | text or null | yes | The name in Aula's text, without its last part in parentheses. |
| `relation` | text or null | yes | The last part in parentheses, for a guardian or a name saved to fetch the child, such as "Mor". |
| `group` | text or null | yes | The last part in parentheses, for a child: its group, such as "3.A". |
| `kind` | [person_kind](#person_kind) or null | yes | Null where the text matches no guardian, name saved to fetch the child, or child. |
| `pickup_id` | [aula_id](#aula_id) or null | yes | Where it is a name saved to fetch the child. |
| `key` | text or null | yes | The name's identity: its words joined by single spaces, case-folded. |

### series

How a plan repeats.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `repeat` | [repeat_read](#repeat_read) | yes |  |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) or null | yes | Excluded; null for no end. |
| `parity` | [week_parity](#week_parity) or null | yes | Only for every_2_weeks. |

### plan

A child's plan for a day; read with nothing planned, every field null or false.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `id` | [aula_id](#aula_id) or null | yes | The plan's id, which a series is deleted by; the dates of one series share it. |
| `entry` | [time_of_day](#time_of_day) or null | yes | Null where Aula's time is its default. |
| `exit` | [time_of_day](#time_of_day) or null | yes | Null for a child that decides itself, and for Aula's default. |
| `leaves_by` | [time_of_day](#time_of_day) or null | yes | The exit, or the end of a self-decider's interval. |
| `exit_type` | [exit_type_read](#exit_type_read) or null | yes |  |
| `exit_with` | [person](#person) or null | yes |  |
| `self_decider` | object or null | yes |  |
| `self_decider.start` | [time_of_day](#time_of_day) | yes |  |
| `self_decider.end` | [time_of_day](#time_of_day) | yes |  |
| `spare_time` | object or null | yes |  |
| `spare_time.start` | [time_of_day](#time_of_day) or null | yes |  |
| `spare_time.end` | [time_of_day](#time_of_day) or null | yes |  |
| `spare_time.comment` | text or null | yes |  |
| `comment` | text or null | yes |  |
| `outside_opening_hours` | boolean | yes | Aula's own flag. |
| `series` | [series](#series) or null | yes | Null where the plan does not repeat. |

### vacation

A vacation of the child: the family's registration, or a run of a request's days answered not coming.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `source` | [vacation_source](#vacation_source) | yes |  |
| `vacation_id` | [aula_id](#aula_id) or null | yes | A registration's; null for a request. |
| `vacation_request_id` | [aula_id](#aula_id) or null | yes | The request's response id; null for a registration. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded. |
| `title` | text or null | yes | The request's title; null for a registration. |
| `comment` | text or null | yes | The guardian's own comment. |
| `editable` | boolean | yes | Whether Aula lets it be deleted; false for a request. |

### sick_report

Whether the child can be reported sick, or the report taken back, now.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `reported` | boolean | yes | Through Aula, where the latest overview read says sick; through Tabulex, where Aula Connect reported the child sick today. |
| `can_report` | boolean | yes | Where there is a route, the child is not reported already, through Aula the guardian has custody or extended access, and through Tabulex no check found it missing or at another institution. |
| `cannot_report` | [sick_report_block](#sick_report_block) or null | yes | Why not; null where it can be reported. |
| `can_undo` | boolean | yes | Where the child is reported through Aula, and the guardian has custody or extended access. |

### days_off

A run of days off: the longest stretch of consecutive dates the child does not attend (attends false), with no date of attends true or null inside it. Every date of one run carries an equal object. The hours and calendar beyond the dates asked for are read as far as the run goes, at most nine weeks beyond them, once a day. Since revision 2.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `start` | [day](#day) or null | yes | The run's first date. Null where the date before it is not known to be attended (attends null) or was not read. |
| `end` | [day](#day) or null | yes | Excluded: the first date after the run, which the child attends (attends true). Null where the date after the run is not known to be attended or was not read. |
| `weekend` | boolean or null | yes | Whether the run holds no date from Monday to Friday, judged by the dates' weekdays and never by their kind. False as soon as a date of the run is a Monday to Friday. True where start and end are known and every date is a Saturday or Sunday. Null otherwise. |
| `name` | text or null | yes | The name covering the most of the run's dates: a closed period's name or a holiday's title, trimmed. Ties go to the one covering the earliest date, then a closed period before a holiday, then the text. Null where none names a date of the run. A vacation never names it. |

### child_day

What a date is for a child, as facts.

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `date` | [day](#day) | yes |  |
| `kind` | [day_kind](#day_kind) or null | yes | Null where an input the kind needs is not read, or, for a child with a timetable, on a weekday without lessons beyond the two weeks of the calendar read around today and after the latest date on which a read of the calendar holds a lesson, as its lessons are not in Aula yet. |
| `attends` | boolean or null | yes | True for school, open and weekday; false for vacation, closed, weekend, holiday and no_school; null where the kind is null or unknown. |
| `school_day` | boolean or null | yes | Whether the child's school holds lessons on the date, whether or not the child attends: true where a lesson is held, on a day of the child's own vacation too; false on a day without lessons, though the institution may be open. Null where it is not known: the calendar was not read for the date, the timetable is not in Aula for it yet, the child has no timetable, or every lesson of the date is cancelled or of a status Aula Connect does not know. Since revision 4. |
| `institution` | [institution_day](#institution_day) | yes |  |
| `holiday` | object or null | yes | A holiday event of the calendar covering the date. |
| `holiday.event_id` | [aula_id](#aula_id) | yes |  |
| `holiday.title` | text | yes |  |
| `vacation` | [vacation](#vacation) or null | yes | The child's vacation covering the date. |
| `school` | object or null | yes | The child's lessons; null where the calendar was not read for the date. |
| `school.lessons` | integer, at least 0 | yes | Held: every lesson but a cancelled one; no support lesson. |
| `school.cancelled` | integer, at least 0 | yes |  |
| `school.unknown` | integer, at least 0 | yes | Lessons of a status Aula Connect does not know. |
| `school.start` | [instant](#instant) or null | yes | The first held lesson's. |
| `school.end` | [instant](#instant) or null | yes | The last held lesson's. |
| `planned` | [plan](#plan) or null | yes | The date's plan; null where the child does not attend the institution that day, the plans were not read, or Aula registers no presence of the child and holds no plan of it that day. |
| `presence` | object | yes |  |
| `presence.state` | [presence_state](#presence_state) or null | yes | Null where nothing was read on the date, or it cannot be known. |
| `presence.phase` | [presence_phase](#presence_phase) or null | yes |  |
| `presence.since` | [day](#day) or null | yes | The first date of a sickness or absence the date is in; a vacation's start. |
| `presence.check_in` | [time_of_day](#time_of_day) or null | yes | Of this date, with a state that says the child came. |
| `presence.check_out` | [time_of_day](#time_of_day) or null | yes | Of this date, where it is gone. |
| `presence.location` | object or null | yes | Where the child is cared for; on the institutions' today only. |
| `presence.location.name` | text | yes |  |
| `presence.location.description` | text or null | yes |  |
| `presence.location.icon` | text or null | yes |  |
| `presence.comment` | text or null | yes | Aula's daily comment, with a state that says the child came; on the institutions' today only. |
| `wrote` | boolean | yes | Whether a message about the child was sent through Aula Connect on the date. |
| `days_off` | [days_off](#days_off) or null | yes | The run of days off this date is in: an object exactly where attends is false, plain weekends included; null where attends is true or null. It follows attends, while presence's state off follows the institution's care, so the two can differ. Since revision 2. |

### request_day_locked

Why one day of a vacation request cannot be answered: it is today or gone by, as Aula takes an answer from the next day; the institution's hours of the day are of Aula's type `closed_day`, a closing day; or the request's deadline has passed.

An open enum: it may gain values.

`today_or_past`, `closed`, `deadline`

### week_plan_status

A week's weekly plan for the child: `published`, it holds a task or a note; `empty`, the institution has weekly plans, but none holds anything for the week; `none`, the institution has no weekly plans.

An open enum: it may gain values.

`published`, `empty`, `none`

### plan_scope

What saving a day of a series changes: the day alone, or the series from it.

A closed enum: a client sends it.

`day`, `series`

## Actions

| Action | Response | Right |
| --- | --- | --- |
| `aula_connect.add_pack_change` | optional | `pack_changes` |
| `aula_connect.add_pickup` | optional | `presence_plans` |
| `aula_connect.add_vacation` | optional | `vacations` |
| `aula_connect.answer_event` | optional | `event_answers` |
| `aula_connect.answer_vacation_request` | optional | `vacation_requests` |
| `aula_connect.book_meeting_time` | optional | `event_answers` |
| `aula_connect.check_change` | only |  |
| `aula_connect.check_sick_report` | only | `sick_reports` |
| `aula_connect.clear_notifications` | optional | `clear_notifications` |
| `aula_connect.decline_meeting` | optional | `event_answers` |
| `aula_connect.delete_pack_change` | optional | `pack_changes` |
| `aula_connect.delete_pickup` | optional | `presence_plans` |
| `aula_connect.delete_plan_repeat` | optional | `presence_plans` |
| `aula_connect.delete_vacation` | optional | `vacations` |
| `aula_connect.get_album` | only | `gallery_read` |
| `aula_connect.get_albums` | only | `gallery_read` |
| `aula_connect.get_event` | only |  |
| `aula_connect.get_go_home_with` | only | `presence_plans` |
| `aula_connect.get_media` | only | `gallery_read` |
| `aula_connect.get_notifications` | only | `unread` |
| `aula_connect.get_opening_hours` | only |  |
| `aula_connect.get_packing` | only |  |
| `aula_connect.get_plan_overlap` | only | `presence_plans` |
| `aula_connect.get_plans` | only |  |
| `aula_connect.get_post` | only | `news_read` |
| `aula_connect.get_posts` | only | `news_read` |
| `aula_connect.get_thread` | only | `messages_read` |
| `aula_connect.get_threads` | only | `messages_read` or by field |
| `aula_connect.get_vacation_requests` | only |  |
| `aula_connect.get_vacations` | only |  |
| `aula_connect.mark_album_seen` | optional | `gallery_seen` |
| `aula_connect.mark_post_seen` | optional | `news_seen` |
| `aula_connect.mark_thread_read` | optional | `messages_mark_read` |
| `aula_connect.mark_thread_unread` | optional | `messages_mark_read` |
| `aula_connect.move_meeting_time` | optional | `event_answers` |
| `aula_connect.probe_widgets` | only | administrator |
| `aula_connect.read` | only | administrator |
| `aula_connect.reply_to_thread` | optional | `messages_reply` |
| `aula_connect.report_sick` | optional | `sick_reports` |
| `aula_connect.save_plan` | optional | `presence_plans` |
| `aula_connect.set_pack_thing_icon` | optional | `pack_changes` |
| `aula_connect.undo_sick` | optional | `sick_reports` |
| `aula_connect.update_pack_standard` | optional | `pack_changes` |
| `aula_connect.get_days` | only |  |
| `aula_connect.get_child` | only |  |

### `aula_connect.add_pack_change`

Change what children bring for a while.

It answers where asked to. It takes the right `pack_changes`. It does what `aula_connect/pack/change/create` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | list of text, 1 to 20 items | yes | The children's devices, all of one login. |
| `start` | [day](#day) | yes |  |
| `changes` | list of [pack_change_request](#pack_change_request), 1 to 50 items | yes |  |
| `end` | [day](#day) or null | no | Excluded; null until further notice. |

**Response**

as `aula_connect/pack/change/create` answers.

**Errors**: `child_not_found`, `device_not_child`, `pack_change_icon`, `pack_change_period`, `pack_change_replaces`, `pack_change_thing`, `pack_change_where`, `right_missing`.

### `aula_connect.add_pickup`

Add a name who may collect children.

It answers where asked to. It takes the right `presence_plans`. It does what `aula_connect/pickup/create` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | list of text, 1 to 20 items | yes | The children's devices, all of one login. |
| `name` | text, at most 100 characters | yes | Stripped before it is saved; 2 characters at least once stripped (`pickup_name_min`), else `pickup_name_length`. |

**Response**

as `aula_connect/pickup/create` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `invalid_request`, `login_expired`, `no_custody`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `pickup_name_length`, `right_missing`, `unsettled`.

### `aula_connect.add_vacation`

Register a vacation.

It answers where asked to. It takes the right `vacations`. It does what `aula_connect/vacation/create` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | list of text, 1 to 20 items | yes | The children's devices, all of one login. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded: a one-day vacation ends the day after. After `start`, which is today or later, and at most a year and a day after it (`vacation_years`), a year after the 29th of February being the 28th; else `vacation_period`. |
| `comment` | text, at most 250 characters or null | no | The comment sent with it; null or left out for none. |

**Response**

as `aula_connect/vacation/create` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `invalid_request`, `login_expired`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `unsettled`, `vacation_period`.

### `aula_connect.answer_event`

Answer an invitation.

It answers where asked to. It takes the right `event_answers`. It does what `aula_connect/event/answer` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `answer` | [event_answer](#event_answer) | yes |  |
| `occurrence` | [day](#day) or null | no | The time's day where the answer is for it alone. |
| `adult_count` | integer, 0 to 20 or null | no |  |
| `child_count` | integer, 0 to 20 or null | no |  |

**Response**

as `aula_connect/event/answer` answers.

**Errors**: `cannot_connect`, `entry_not_loaded`, `event_answer_scope_missing`, `event_not_answerable`, `event_not_found`, `event_participants_none`, `event_participants_too_many`, `login_expired`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `unsettled`.

### `aula_connect.answer_vacation_request`

Answer a vacation request.

It answers where asked to. It takes the right `vacation_requests`. It does what `aula_connect/vacation_request/answer` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `vacation_request_id` | [aula_id](#aula_id) | yes |  |
| `days` | list of object, 1 to 62 items | yes |  |
| `days[].date` | [day](#day) | yes |  |
| `days[].is_coming` | boolean | yes |  |
| `days[].entry` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `days[].exit` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `comment` | text, at most 1000 characters or null | no | The comment sent with the answer; null or left out for none. |

**Response**

as `aula_connect/vacation_request/answer` answers.

**Errors**: `cannot_connect`, `child_not_found`, `entry_not_loaded`, `login_expired`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `vacation_request_not_found`, `right_missing`, `unsettled`, `invalid_request`, `device_not_child`, `vacation_request_day_locked`, `vacation_request_day_unanswered`, `vacation_request_times_missing`, `plan_times_order`, `plan_outside_hours`.

### `aula_connect.book_meeting_time`

Book a meeting time.

It answers where asked to. It takes the right `event_answers`. It does what `aula_connect/meeting/book` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `slot_id` | [aula_id](#aula_id) | yes |  |
| `index` | integer, at least 0 | yes |  |

**Response**

as `aula_connect/meeting/book` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `event_not_found`, `invalid_request`, `login_expired`, `meeting_time_not_booked`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `slot_taken`, `unsettled`.

### `aula_connect.check_change`

Read back a listed change.

It only answers. It does what `aula_connect/unsettled/check` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `unsettled_id` | text, at most 64 characters | yes |  |

**Response**

as `aula_connect/unsettled/check` answers.

**Errors**: `cannot_connect`, `login_expired`, `unsettled_not_found`.

### `aula_connect.check_sick_report`

What reporting a child sick would do.

It only answers. It takes the right `sick_reports`. It does what `aula_connect/sick/check` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |

**Response**

as `aula_connect/sick/check` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `login_expired`, `right_missing`, `sick_report_unprepared`.

### `aula_connect.clear_notifications`

Clear notifications.

It answers where asked to. It takes the right `clear_notifications`. It does what `aula_connect/notification/clear` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `kind` | [notification_clear_kind](#notification_clear_kind) or null | no |  |

**Response**

as `aula_connect/notification/clear` answers.

**Errors**: `cannot_connect`, `entry_not_loaded`, `invalid_request`, `login_expired`, `not_cleared`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `unsettled`.

### `aula_connect.decline_meeting`

Decline a meeting.

It answers where asked to. It takes the right `event_answers`. It does what `aula_connect/meeting/decline` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `slot_id` | [aula_id](#aula_id) or null | no |  |
| `index` | integer, at least 0 or null | no |  |

**Response**

as `aula_connect/meeting/decline` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `event_not_found`, `invalid_request`, `login_expired`, `meeting_time_not_booked`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `slot_taken`, `unsettled`.

### `aula_connect.delete_pack_change`

Delete a change of what is brought.

It answers where asked to. It takes the right `pack_changes`. It does what `aula_connect/pack/change/delete` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `change_id` | text, at most 64 characters | yes |  |

**Response**

as `aula_connect/pack/change/delete` answers.

**Errors**: `right_missing`.

### `aula_connect.delete_pickup`

Delete a name who may collect.

It answers where asked to. It takes the right `presence_plans`. It does what `aula_connect/pickup/delete` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `pickup_id` | [aula_id](#aula_id) | yes |  |

**Response**

as `aula_connect/pickup/delete` answers.

**Errors**: `cannot_connect`, `entry_not_loaded`, `invalid_request`, `login_expired`, `no_custody`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `pickup_not_found`, `right_missing`, `unsettled`.

### `aula_connect.delete_plan_repeat`

Delete a repeated plan from a day on.

It answers where asked to. It takes the right `presence_plans`. It does what `aula_connect/plan/repeat/delete` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `plan_id` | [aula_id](#aula_id) | yes |  |
| `date` | [day](#day) | yes |  |

**Response**

as `aula_connect/plan/repeat/delete` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `invalid_request`, `login_expired`, `no_custody`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `plan_day_closed`, `plan_day_past`, `plan_day_too_far`, `plan_day_vacation`, `plan_day_weekend`, `right_missing`, `unsettled`.

### `aula_connect.delete_vacation`

Delete a vacation.

It answers where asked to. It takes the right `vacations`. It does what `aula_connect/vacation/delete` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `vacation_id` | [aula_id](#aula_id) | yes |  |

**Response**

as `aula_connect/vacation/delete` answers.

**Errors**: `cannot_connect`, `entry_not_loaded`, `invalid_request`, `login_expired`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `unsettled`, `vacation_not_found`.

### `aula_connect.get_album`

Read an album's page.

It only answers. It takes the right `gallery_read`. It does what `aula_connect/album/get` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `album_id` | [aula_id](#aula_id) | yes |  |
| `page` | integer, at least 0 | no | 0 is the first page; the integration sets the page size. Default `0`. |

**Response**

as `aula_connect/album/get` answers.

**Errors**: `cannot_connect`, `login_expired`, `right_missing`.

### `aula_connect.get_albums`

Read the newest albums.

It only answers. It takes the right `gallery_read`. It does what `aula_connect/album/subscribe` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |

**Response**

as `aula_connect/album/subscribe` answers.

**Errors**: `cannot_connect`, `login_expired`, `right_missing`.

### `aula_connect.get_event`

Read one event.

It only answers. It does what `aula_connect/event/get` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `device_id` | text | no | The child asked for. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `occurrence` | [day](#day) or null | no | The day of the time asked, where the event repeats. |

**Response**

as `aula_connect/event/get` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `event_not_found`, `login_expired`.

### `aula_connect.get_go_home_with`

Read who a child may go home with.

It only answers. It takes the right `presence_plans`. It does what `aula_connect/go_home_with/list` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |

**Response**

as `aula_connect/go_home_with/list` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `login_expired`, `right_missing`.

### `aula_connect.get_media`

Read one picture or video.

It only answers. It takes the right `gallery_read`.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `media_id` | [aula_id](#aula_id) | yes |  |

**Response**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `media` | [media](#media) | yes |  |

**Errors**: `right_missing`, `cannot_connect`, `login_expired`, `media_not_found`.

### `aula_connect.get_notifications`

Read what is unread.

It only answers. It takes the right `unread`. It does what `aula_connect/unread/subscribe` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |

**Response**

as `aula_connect/unread/subscribe` answers.

**Errors**: `cannot_connect`, `login_expired`, `right_missing`.

### `aula_connect.get_opening_hours`

Read an institution's hours.

It only answers. It does what `aula_connect/opening_hours/get` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded; at most opening_hours_days after start. |

**Response**

as `aula_connect/opening_hours/get` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `invalid_period`, `login_expired`.

### `aula_connect.get_packing`

Read what a child brings on a day.

It only answers.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `date` | [day](#day) | yes |  |

**Response**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `date` | [day](#day) | yes |  |
| `pack` | list of [pack_item](#pack_item) | yes |  |
| `changes` | list of [pack_change](#pack_change) | yes |  |

**Errors**: `child_not_found`, `cannot_connect`, `login_expired`, `device_not_child`.

### `aula_connect.get_plan_overlap`

Read what a repeating plan would overwrite.

It only answers. It takes the right `presence_plans`. It does what `aula_connect/plan/overlap/get` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `date` | [day](#day) | yes |  |
| `repeat` | [repeat](#repeat) | no | Default `"never"`. |
| `repeat_end` | [day](#day) or null | no | Excluded. |

**Response**

as `aula_connect/plan/overlap/get` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `login_expired`, `no_custody`, `right_missing`.

### `aula_connect.get_plans`

Read a child's coming and going.

It only answers. It does what `aula_connect/plan/subscribe` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded; at most plan_days after start. |

**Response**

as `aula_connect/plan/subscribe` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `invalid_period`, `login_expired`.

### `aula_connect.get_post`

Read one post alone, which may tell Aula it was read.

It only answers. It takes the right `news_read`.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `post_id` | [aula_id](#aula_id) | yes |  |

**Response**

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `post` | [post](#post) | yes |  |

**Errors**: `right_missing`, `cannot_connect`, `login_expired`, `post_not_found`.

### `aula_connect.get_posts`

Read the newest posts.

It only answers. It takes the right `news_read`. It does what `aula_connect/post/subscribe` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |

**Response**

as `aula_connect/post/subscribe` answers.

**Errors**: `cannot_connect`, `login_expired`, `right_missing`.

### `aula_connect.get_thread`

Read a thread's messages.

It only answers. It takes the right `messages_read`. It does what `aula_connect/thread/get` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `thread_id` | [aula_id](#aula_id) | yes |  |
| `page` | integer, at least 0 or null | no | The page of thread/list the thread was read on, where known. |

**Response**

as `aula_connect/thread/get` answers.

**Errors**: `cannot_connect`, `login_expired`, `right_missing`, `thread_not_found`, `thread_sensitive`.

### `aula_connect.get_threads`

Read the threads: the newest, a page further back, or those about a child.

It only answers. It takes the right `messages_read`. Given `device_id`, it takes the right `messages_reply` in its place. It does what `aula_connect/thread/list` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `page` | integer, at least 0 or null | no | Without a child alone: a page of the threads further back, 0 the newest, read from Aula now. |
| `device_id` | text | no | A child: its threads that can be replied in, as child/thread/list answers, with that command's right. Takes no page. |
| `thread_ids` | list of [aula_id](#aula_id), at most 10 items | no | With a child alone: threads to find further back than the newest page too. |

**Response**

as `aula_connect/thread/list` answers or as `aula_connect/child/thread/list` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `login_expired`, `right_missing`, `threads_child_or_page`.

### `aula_connect.get_vacation_requests`

Read a child's vacation requests.

It only answers. It does what `aula_connect/vacation_request/list` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |

**Response**

as `aula_connect/vacation_request/list` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `login_expired`.

### `aula_connect.get_vacations`

Read a child's vacations.

It only answers. It does what `aula_connect/vacation/list` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |

**Response**

as `aula_connect/vacation/list` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `login_expired`.

### `aula_connect.mark_album_seen`

Mark an album's pictures seen.

It answers where asked to. It takes the right `gallery_seen`. It does what `aula_connect/album/mark_seen` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `album_id` | [aula_id](#aula_id) | yes |  |

**Response**

as `aula_connect/album/mark_seen` answers.

**Errors**: `cannot_connect`, `entry_not_loaded`, `invalid_request`, `login_expired`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `unsettled`.

### `aula_connect.mark_post_seen`

Mark a post seen.

It answers where asked to. It takes the right `news_seen`. It does what `aula_connect/post/mark_seen` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `post_id` | [aula_id](#aula_id) | yes |  |

**Response**

as `aula_connect/post/mark_seen` answers.

**Errors**: `cannot_connect`, `entry_not_loaded`, `invalid_request`, `login_expired`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `unsettled`.

### `aula_connect.mark_thread_read`

Mark a thread read.

It answers where asked to. It takes the right `messages_mark_read`. It does what `aula_connect/thread/mark_read` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `thread_id` | [aula_id](#aula_id) | yes |  |
| `page` | integer, at least 0 or null | no | The page of thread/list the thread was read on, where known. |

**Response**

as `aula_connect/thread/mark_read` answers.

**Errors**: `cannot_connect`, `entry_not_loaded`, `invalid_request`, `login_expired`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `thread_not_found`, `thread_sensitive`, `unsettled`.

### `aula_connect.mark_thread_unread`

Mark a thread unread.

It answers where asked to. It takes the right `messages_mark_read`. It does what `aula_connect/thread/mark_unread` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `thread_id` | [aula_id](#aula_id) | yes |  |
| `page` | integer, at least 0 or null | no | The page of thread/list the thread was read on, where known. |

**Response**

as `aula_connect/thread/mark_unread` answers.

**Errors**: `cannot_connect`, `entry_not_loaded`, `invalid_request`, `login_expired`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `thread_not_found`, `thread_sensitive`, `unsettled`.

### `aula_connect.move_meeting_time`

Move a meeting time.

It answers where asked to. It takes the right `event_answers`. It does what `aula_connect/meeting/move` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `event_id` | [aula_id](#aula_id) | yes |  |
| `slot_id` | [aula_id](#aula_id) | yes |  |
| `index` | integer, at least 0 | yes |  |

**Response**

as `aula_connect/meeting/move` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `event_not_found`, `invalid_request`, `login_expired`, `meeting_time_not_booked`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `slot_taken`, `unsettled`.

### `aula_connect.probe_widgets`

Probe how the services of Aula's widgets log in; for an administrator.

It only answers. For an administrator.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `reads` | list of text | no | Addresses to read too, with GET; one whose path or query names a change is refused, and nothing is read. |

**Response**

object.

**Errors**: `cannot_connect`, `login_expired`, `probe_read_changes`.

### `aula_connect.read`

Read one of Aula's methods as it answers; for an administrator.

It only answers. For an administrator.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `method` | text | yes |  |
| `params` | map of text to text | no |  |
| `reveal` | boolean or list of text | no |  |
| `body` | object | no |  |

**Response**

object.

**Errors**: `method_not_read_only`, `cannot_connect`, `login_expired`.

### `aula_connect.reply_to_thread`

Reply in a thread.

It answers where asked to. It takes the right `messages_reply`. It does what `aula_connect/thread/reply` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `device_id` | text | no | The child the thread is about, to remember it for. |
| `thread_id` | [aula_id](#aula_id) | yes |  |
| `text` | text, 1 to 6600 characters | yes | Checked coarsely here; the library's count after escaping is the authority. |
| `page` | integer, at least 0 or null | no | The page of thread/list the thread was read on, where known. |

**Response**

as `aula_connect/thread/reply` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `login_expired`, `message_too_long`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `thread_not_found`, `unsettled`.

### `aula_connect.report_sick`

Report a child sick today.

It answers where asked to. It takes the right `sick_reports`. It does what `aula_connect/sick/report` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |

**Response**

as `aula_connect/sick/report` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `invalid_request`, `login_expired`, `no_custody`, `no_sick_route`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `sick_report_unprepared`, `unsettled`.

### `aula_connect.save_plan`

Plan a day's coming and going.

It answers where asked to. It takes the right `presence_plans`. It does what `aula_connect/plan/save` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `date` | [day](#day) | yes |  |
| `exit_type` | [exit_type](#exit_type) or null | no |  |
| `entry` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `exit` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `exit_with` | text, at most 200 characters or null | no | Who the child goes home with, by name; null for none. For `picked_up_by`, a guardian's name or a name saved for the child, matched by its words, case-folded, without a closing parenthesis, is sent as Aula names it - a guardian's with their relation in parentheses - where one alone has it; any other name is first saved as one who may collect the child, in the same change. For `go_home_with`, one of the children `go_home_with/list` lists: by its name and group as Aula names it, or by its name where one listed child alone has it; it is sent as Aula names it, else `plan_go_home_with_unknown`. |
| `self_decider_start` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `self_decider_end` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `comment` | text, at most 250 characters or null | no |  |
| `spare_time` | object or null | no |  |
| `spare_time.start` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `spare_time.end` | [time_of_day_request](#time_of_day_request) or null | no |  |
| `spare_time.comment` | text, at most 250 characters or null | no |  |
| `repeat` | [repeat](#repeat) | no | Default `"never"`. |
| `repeat_end` | [day](#day) or null | no | Excluded; null for no end. |
| `scope` | [plan_scope](#plan_scope) or null | no | Required where the date's plan is a day of a series: `day` saves the day alone, as not repeating, with the series' end, and `repeat` and `repeat_end` are not used; `series` saves the series from the day, with `repeat` and `repeat_end` the series' as they are to be saved. Else `plan_field_missing`. |

**Response**

as `aula_connect/plan/save` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `invalid_request`, `login_expired`, `no_custody`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `pickup_name_length`, `pickup_not_found`, `plan_day_closed`, `plan_day_past`, `plan_day_too_far`, `plan_day_unsupported`, `plan_day_vacation`, `plan_day_weekend`, `plan_field_missing`, `plan_go_home_with_unknown`, `plan_outside_hours`, `plan_repeat_end`, `plan_times_order`, `right_missing`, `unsettled`.

### `aula_connect.set_pack_thing_icon`

Set a thing's icon.

It answers where asked to. It takes the right `pack_changes`. It does what `aula_connect/pack/thing/update` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login's config entry. |
| `thing` | text, 1 to 200 characters | yes | Its name, ignoring case. |
| `icon` | text matching `^mdi:`, at most 100 characters or null | no | Null, or left out, for none. |

**Response**

as `aula_connect/pack/thing/update` answers.

**Errors**: `pack_change_icon`, `right_missing`, `thing_not_found`.

### `aula_connect.undo_sick`

Take back today's sick report.

It answers where asked to. It takes the right `sick_reports`. It does what `aula_connect/sick/undo` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |

**Response**

as `aula_connect/sick/undo` answers.

**Errors**: `cannot_connect`, `child_not_found`, `device_not_child`, `entry_not_loaded`, `invalid_request`, `login_expired`, `no_custody`, `not_done`, `not_sent`, `not_written`, `outcome_unknown`, `right_missing`, `sick_report_final`, `unsettled`.

### `aula_connect.update_pack_standard`

Change what children always bring.

It answers where asked to. It takes the right `pack_changes`. It does what `aula_connect/pack/standard/update` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | list of text, 1 to 20 items | yes | The children's devices, all of one login. |
| `changes` | list of [pack_change_request](#pack_change_request), 1 to 50 items | yes |  |

**Response**

as `aula_connect/pack/standard/update` answers.

**Errors**: `child_not_found`, `device_not_child`, `pack_change_icon`, `pack_change_replaces`, `pack_change_thing`, `pack_change_where`, `right_missing`.

### `aula_connect.get_days`

Read the facts of a child's days.

It only answers. It does what `aula_connect/day/subscribe` does.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |
| `start` | [day](#day) | yes |  |
| `end` | [day](#day) | yes | Excluded; at most day_days after start. |

**Response**

as `aula_connect/day/subscribe` answers.

**Errors**: `child_not_found`, `device_not_child`, `invalid_period`.

### `aula_connect.get_child`

Read a child as the children subscribed to send it.

It only answers.

**Fields**

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `device_id` | text | yes | The child's device. |

**Response**

as `aula_connect/child/subscribe` answers.

**Errors**: `child_not_found`, `device_not_child`.

## Entities

| Entity | One per | States | Attributes |
| --- | --- | --- | --- |
| `sensor.aula_<child>_<institution>_status` | child | `upcoming`, `not_arrived`, `did_not_come`, `present`, `sleeping`, `field_trip`, `spare_time_activity`, `physical_placement`, `gone`, `sick`, `absent`, `vacation`, `off`, `not_registered`. The child's presence state today, as the day's facts tell it; unknown where it is not known. | `check_in_time`: [attribute_time](#attribute_time) or null; `check_out_time`: [attribute_time](#attribute_time) or null; `check_in_time_expected`: [attribute_time](#attribute_time) or null; `check_out_time_expected`: [attribute_time](#attribute_time) or null; `exit_with`: text or null; `institution_name`: text or null; `location_description`: text or null; `location_icon`: text or null; `location_name`: text or null; `main_group`: text; `date`: [day](#day); `phase`: [presence_phase](#presence_phase) or null; `since`: [day](#day) or null |
| `sensor.aula_<child>_<institution>_presence` | child | `expected`, `gone`, `in_care`, `none`, `not_coming`. The phase of the child's presence today; unknown where it is not known. | `check_in_time`: [attribute_time](#attribute_time) or null; `check_out_time`: [attribute_time](#attribute_time) or null; `check_in_time_expected`: [attribute_time](#attribute_time) or null; `check_out_time_expected`: [attribute_time](#attribute_time) or null; `exit_with`: text or null; `institution_name`: text or null; `main_group`: text |
| `sensor.aula_<child>_<institution>_present_duration` | child | Minutes from today's check-in to its check-out, or to now while the child is in care; unknown otherwise. | `check_in_time`: [attribute_time](#attribute_time) or null; `check_out_time`: [attribute_time](#attribute_time) or null; `main_group`: text |
| `calendar.aula_<child>_<institution>_events` | child |  |  |
| `calendar.aula_<child>_<institution>_weekly_plans` | child |  |  |
| `calendar.aula_<child>_<institution>_birthdays` | child |  |  |
| `calendar.aula_<child>_<institution>_easyiq_weekly_plans` | child |  |  |
| `calendar.aula_<child>_<institution>_newsletter` | child |  |  |
| `image.aula_<child>_<institution>_picture` | child |  | `child_id`: [aula_id](#aula_id) |
| `todo.aula_<child>_<institution>_important` | child |  |  |
| `binary_sensor.aula_<child>_<institution>_school_today` | child | On where the date's kind is school; off for any other kind; unknown where the kind is not known. | `start`: [instant](#instant) or null; `end`: [instant](#instant) or null |
| `binary_sensor.aula_<child>_<institution>_school_tomorrow` | child | On where the date's kind is school; off for any other kind; unknown where the kind is not known. | `start`: [instant](#instant) or null; `end`: [instant](#instant) or null |
| `sensor.aula_<child>_<institution>_school_start` | child | Today's first or last held lesson, where the kind of today is school; unknown otherwise. |  |
| `sensor.aula_<child>_<institution>_school_end` | child | Today's first or last held lesson, where the kind of today is school; unknown otherwise. |  |
| `binary_sensor.aula_<child>_<institution>_vacation_request` | child |  | `count`: integer, at least 0 or null; `deadline`: [day](#day) or null |
| `calendar.aula_events_<parent>_<institution>` | parent |  |  |
| `binary_sensor.aula_unread_message` | login |  | `total`: integer, at least 0; `subject`: text or null; `text`: text or null; `timestamp`: [instant](#instant) or null; `recipients`: text or null; `sensitive`: boolean; `muted`: boolean; `marked`: boolean |
| `binary_sensor.aula_unread_post` | login |  | `total`: integer, at least 0; `alert`: boolean; `title`: text or null |
| `binary_sensor.aula_unread_calendar` | login |  | `total`: integer, at least 0; `alert`: boolean; `title`: text or null; `all_day`: boolean or null; `start_datetime`: [instant](#instant) or null; `end_datetime`: [instant](#instant) or null |
| `binary_sensor.aula_unread_gallery` | login |  | `total`: integer, at least 0 |
| `binary_sensor.aula_unread_presence` | login |  | `total`: integer, at least 0; `alert`: boolean; `title`: text or null; `text`: text or null; `start_datetime`: [instant](#instant) or null; `end_datetime`: [instant](#instant) or null |
| `event.aula_calendar` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |
| `event.aula_schedule` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |
| `event.aula_presence` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |
| `event.aula_messages` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |
| `event.aula_posts` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |
| `event.aula_pictures` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |
| `event.aula_documents` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |
| `event.aula_administration` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |
| `event.aula_file_scanning` | login |  | `event_type`: [event_type](#event_type); `config_entry_id`; `device_id`; `child_id`; `event_id`; `vacation_request_id`; `post_id`; `thread_id`; `album_id`; `media_ids`; `common_file_id`; `document_id`; `subject`; `title` |

### Event data

The event entities fire these event types:

[event_type](#event_type).

Each with this data:

| Field | Type | Always | Description |
| --- | --- | --- | --- |
| `config_entry_id` | text | yes | The login. |
| `device_id` | text or null | yes | The child's device, where Aula names a child. |
| `child_id` | [aula_id](#aula_id) or null | yes |  |
| `event_id` | [aula_id](#aula_id) or null | yes |  |
| `vacation_request_id` | [aula_id](#aula_id) or null | yes | The vacation request's id, as `aula_connect/vacation_request/list` gives it; null where the item is about none. |
| `post_id` | [aula_id](#aula_id) or null | yes |  |
| `thread_id` | [aula_id](#aula_id) or null | yes |  |
| `album_id` | [aula_id](#aula_id) or null | yes |  |
| `media_ids` | list of [aula_id](#aula_id) | yes |  |
| `common_file_id` | [aula_id](#aula_id) or null | yes |  |
| `document_id` | [aula_id](#aula_id) or null | yes |  |
| `subject` | text or null | yes | Of a message: its thread's subject, never its text; none of a sensitive thread. |
| `title` | text or null | yes | Of a post: its title. |

### To-do items

- `uid`: A task's id, as week/subscribe sends it and task/tick takes it.
