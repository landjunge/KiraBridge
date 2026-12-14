"""Mail's isolated message contract. No mailbox, Apple Events or live AX source."""

import secrets
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

from .resolver import Unresolved, named, one


def make_message(path):
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = "fixture@example.invalid"
    message["To"] = "receiver@example.invalid"
    message["Subject"] = "KiraBridge Prüfung " + secrets.token_hex(8)
    message.set_content("Testnachricht " + secrets.token_hex(12), charset="utf-8")
    path.write_bytes(message.as_bytes())
    # The reference comes from the generator, not the simulated UI.
    return str(message["Subject"]), message.get_content().replace("\r\n", "\n")


def simulated_window(path):
    """Project the independently parsed MIME file into a minimal AX fixture."""
    with path.open("rb") as stream:
        message = BytesParser(policy=policy.default).parse(stream)
    if (
        message.defects
        or message.get_content_type() != "text/plain"
        or message.is_multipart()
        or message.get_content_disposition() is not None
    ):
        raise Unresolved("unsupported_message")
    subject = str(one(message.get_all("Subject", [])))
    return [
        {"role": "AXWindow", "title": subject, "element_token": "window"},
        {"role": "AXGroup", "parent_token": "window", "element_token": "header"},
        {
            "role": "AXStaticText",
            "parent_token": "header",
            "element_token": "subject",
            "value": subject,
            "value_eof": True,
        },
        {
            "role": "AXWebArea",
            "parent_token": "window",
            "element_token": "body",
            "value": message.get_content().replace("\r\n", "\n"),
            "value_eof": True,
        },
    ]


def subject_observation(nodes, expected):
    """Only the header confirms the title. A matching string in the body cannot."""
    subject, body = expected
    window = one(named(nodes, "AXWindow"))
    if window.get("title_truncated") or window["title"] != subject:
        raise Unresolved("window_mismatch")
    children = [n for n in nodes if n.get("parent_token") == window["element_token"]]
    header = one(named(children, "AXGroup"))
    fields = [n for n in nodes if n.get("parent_token") == header["element_token"]]
    field = one(named(fields, "AXStaticText"))
    if field.get("value_eof") is not True:
        raise Unresolved("incomplete")
    if field.get("value") != subject:
        raise Unresolved("header_mismatch")
    identity = tuple(n["element_token"] for n in (window, header, field))
    areas = list(named(children, "AXWebArea"))
    if len(areas) != 1 or areas[0].get("value_eof") is not True:
        return identity, None
    if areas[0].get("value") != body:
        raise Unresolved("body_mismatch")
    return identity, areas[0]["element_token"]


def check_message(read_window, expected):
    first, body = subject_observation(read_window(), expected)
    second, again = subject_observation(read_window(), expected)
    if first != second:
        raise Unresolved("changed")
    return {
        "source": "synthetic_ax",
        "subject": "matched",
        "body": "matched" if body and body == again else "unconfirmed",
    }
