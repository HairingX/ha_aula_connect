"""The integration's constants, and the unique id of an entry."""

from datetime import date, datetime, time, timedelta
import hashlib
from zoneinfo import ZoneInfo

from aula_connect import AnomalyKind
from homeassistant.util import dt as dt_util

MANUFACTURER = "Aula"
DOMAIN = "aula_connect"

API = 1
"""The version of the websocket API and the actions, raised only where they break a client."""
API_REVISION = 1
"""The revision of the API within its version, raised with each addition a client can rely on."""
DEPRECATED: tuple[dict[str, str | int], ...] = ()
"""What the API keeps until its next version, each with its kind, its name and the revision it
was deprecated in."""

INSTITUTION_ZONE = ZoneInfo("Europe/Copenhagen")
"""The time zone of every institution in Aula, which every day and time of day is formed in,
whatever Home Assistant's own zone."""


def institution_now() -> datetime:
    """The institutions' clock now."""
    return dt_util.now(INSTITUTION_ZONE)


def institution_today() -> date:
    """The institutions' date today."""
    return institution_now().date()


def institution_midnight(day: date) -> datetime:
    """The first moment of `day` by the institutions' clock."""
    return datetime.combine(day, time(), INSTITUTION_ZONE)


CONF_ACCESS_TOKEN = "access_token"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_TOKEN_EXPIRES_AT = "token_expires_at"
CONF_MITID_USERNAME = "mitid_username"
CONF_AUTH_METHOD = "auth_method"
AUTH_METHOD_APP = "APP"
CONF_ENTITY_PREFIX = "entity_prefix"
"""The name the entry was set up under, which its entities' unique ids start with."""

IMPORTANT = "important"
"""The key of a child's list of what its weekly plan marks as important."""
WAS_HOMEWORK = {"homework": "important", "lektier": "vigtigt"}
"""The words for that list in an entity id before it was named so, each with its word now."""

CONF_PERSON = "person"
"""The option naming the `person` the entry's login belongs to; none for a login everyone uses."""
CONF_OWNER_RIGHTS = "owner_rights"
"""The option naming what the user the login belongs to may do through it."""
CONF_REPORT_NEW = "report_new"
"""The option asking for a repair issue whenever Aula sends what Aula Connect does not know, for
those who help develop it; off unless chosen."""

CONF_THINGS = "things"
"""The option an entry of minor version 8 or older holds the family's things to bring in, which
the entry's migration moves to its store of what is brought."""
CONF_PACKING = "packing"
"""The option an entry of minor version 8 or older holds the family's packing rules in, which the
entry's migration moves to its store of what is brought."""

CONF_SHARED_RIGHTS = "shared_rights"
"""The option naming what everyone else may do through the login - other users and
automations - and what of it becomes entities, which every user reads; everyone where the login
belongs to no one. A script or an assistant acts as the user who starts it or speaks to it."""

RIGHTS = [
    "unread",
    "news_read",
    "news_seen",
    "gallery_read",
    "gallery_seen",
    "messages_read",
    "messages_mark_read",
    "messages_reply",
    "contacts",
    "sick_reports",
    "vacations",
    "vacation_requests",
    "presence_plans",
    "event_answers",
    "clear_notifications",
    "pack_changes",
]
"""What may be done through a login, besides reading the children's days, which is always
allowed: see what is unread; read the news and mark it seen; see the pictures and mark them seen;
read the messages, mark them read and reply; read the contact lists; report sick; register
vacations; answer vacation requests; plan when a child comes and goes and who fetches it; answer
invitations and book meeting times; clear Aula's notifications; and change what is to be packed,
which is kept in Home Assistant alone."""
RETIRED_RIGHTS = ["tools"]
"""The rights an entry of minor version 8 or older may hold that no longer exist, which the entry's
migration takes out of both sets."""
DEFAULT_SHARED_RIGHTS = ["news_read", "gallery_read", "contacts", "pack_changes"]
"""What everyone but the user a login belongs to may do until its options say otherwise, whether
it belongs to someone or not: read the news, the pictures and the contact lists, and change what
is to be packed; nothing that is unread, nor any change in Aula, as those are the guardian's own."""
NEW_RIGHTS = ["pack_changes"]
"""The rights added since the rights were chosen, which an entry gets in both sets."""
NEW_OWNER_RIGHTS: dict[int, list[str]] = {7: ["presence_plans"], 8: ["event_answers"]}
"""The rights added since the rights were chosen that change Aula, by the entry's minor version that
added them, which an entry's owner gets and the shared set does not."""
NEEDS_UNREAD = ["news_seen", "gallery_seen", "messages_mark_read", "clear_notifications"]
"""The rights that mark what is unread as seen or clear Aula's notifications of it, which act only
on what is shown as unread: each is of no use without the right to see what is unread."""


def account_id(mitid_username: str) -> str:
    """The unique id of the entry for a MitID account; the user ID itself is a credential."""
    return hashlib.sha256(mitid_username.strip().encode()).hexdigest()


ANOMALY_WINDOW = timedelta(days=1)
"""How long what Aula sent that is not known keeps its repair issue after it was last met."""


def anomaly_issue_id(kind: str, entry_id: str) -> str:
    """The id of the repair issue for one kind of anomaly of an entry."""
    return f"{kind}_{entry_id}"


CONTRIBUTING_URL = "https://github.com/HairingX/ha_aula_connect/blob/main/CONTRIBUTING.md"
"""How to report a problem: search first, then the form that fits."""

ANOMALY_HELP: dict[AnomalyKind, str] = {
    AnomalyKind.API_VERSION_CHANGED: f"{CONTRIBUTING_URL}#aulas-api-has-a-new-version",
    AnomalyKind.UNKNOWN_NOTIFICATION_AREA: f"{CONTRIBUTING_URL}#aula-sends-notifications-aula-connect-does-not-know",
    AnomalyKind.UNREADABLE_RESPONSE: f"{CONTRIBUTING_URL}#aula-connect-could-not-read-an-answer-from-aula",
    AnomalyKind.UNKNOWN_SHAPE: f"{CONTRIBUTING_URL}#aula-sends-answers-in-a-new-shape",
    AnomalyKind.UNKNOWN_VALUE: f"{CONTRIBUTING_URL}#aula-sends-a-value-aula-connect-does-not-know",
}
"""Where each kind of repair issue tells what to do."""

REPORTED_NEW = tuple(kind for kind in AnomalyKind if kind is not AnomalyKind.UNKNOWN_VALUE)
"""The kinds of what Aula sent that is not known that are told only where the options ask: a
value not known is raised for everyone, as its fact is shown as unknown until it is known."""
