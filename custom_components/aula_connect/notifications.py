"""What is read of Aula's notifications: grouped by the area Aula names, each field from the
notification's model where that has it."""

from aula_connect.api.models.module import AulaGalleryNotification, AulaNotification, AulaPostNotification

ALBUM = "Album"
CALENDAR = "Calendar"
GALLERY = "Gallery"
MESSAGES = "Messages"
POSTS = "Posts"
PRESENCE = "Presence"


def field_of[T](notification: AulaNotification, name: str, kind: type[T]) -> T | None:
    """The notification's field `name`, where its model has one and Aula sent a value of `kind`; else None."""
    value: object = getattr(notification, name, None)
    return value if isinstance(value, kind) else None


def pictures(notification: AulaNotification) -> int | None:
    """How many new pictures or videos a notification tells of: one for one of an album, as many
    as one of the gallery names, none where it names none; None for one of another area."""
    if notification.notification_area == ALBUM:
        return 1
    if notification.notification_area == GALLERY:
        return len(notification.media_ids or []) if isinstance(notification, AulaGalleryNotification) else 0
    return None


def post_title(notification: AulaNotification) -> str | None:
    """The title of the post a notification is about, where Aula sent one."""
    if isinstance(notification, AulaPostNotification):
        return notification.title
    return field_of(notification, "post_title", str)
