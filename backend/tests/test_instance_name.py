"""The name of this copy of the app (D100): set on Settings, sent with every message."""

import json

import httpx
import pytest
import respx

from mcui import instance
from mcui.api.deps import CSRF_HEADER
from mcui.notify import kinds, mail
from tests.test_api import app, client, login, services  # noqa: F401
from tests.test_mail import cfg
from tests.test_notify import SLACK, channel, public_dns, svc  # noqa: F401

EV = [
    {
        "event": "fired",
        "alert": {
            "id": 1,
            "severity": "critical",
            "title": "osd.2 full",
            "detail": "d",
            "link": "/x",
            "fired_at": 0,
        },
    }
]


def test_clean():
    assert instance.clean("  Home   lab ") == "Home lab"
    assert instance.clean("") is None and instance.clean("microcloud-ui") is None
    assert instance.clean("Ünïcødé 🌩") == "Ünïcødé 🌩"
    # line breaks of any kind fold into spaces; other control characters are refused
    assert instance.clean("a\nb\x85c\u2028d") == "a b c d"
    bad_ones = ["x" * 61, "a\x00b", "a\x1bb", "a\x9bb"]
    # invisible or direction-changing (D100 review): RLO, zero-width space, BOM, soft
    # hyphen, a tag character, an isolate
    bad_ones += ["Lab\u202e", "a\u200bb", "\ufeffa", "a\u00adb", "a\U000e0041", "\u2066a"]
    for bad in bad_ones:
        with pytest.raises(ValueError):
            instance.clean(bad)
    assert instance.heading("microcloud-ui") == "microcloud-ui"
    assert instance.heading("Home lab") == "Home lab · microcloud-ui"


async def test_setting_it(app, services):  # noqa: F811
    async with client(app) as c:
        assert (await c.get("/api/health")).json()["name"] == "microcloud-ui"
        h = {CSRF_HEADER: await login(c, "admin", "adminpw")}
        r = await c.put("/api/settings/general", json={"name": " Home  lab "}, headers=h)
        assert r.json() == {"name": "Home lab", "default": "microcloud-ui"}
        assert (await c.get("/api/health")).json()["name"] == "Home lab"
        r = await c.put("/api/settings/general", json={"name": "a\x1b[31mb"}, headers=h)
        assert r.status_code == 400 and "one line" in r.text
        # authenticator apps list it (with no colon: they split the label there)
        await c.put("/api/settings/general", json={"name": "Lab: west"}, headers=h)
        uri = (await c.post("/api/auth/2fa/setup", headers=h)).json()["uri"]
        assert "issuer=microcloud-ui%20%28Lab%20%20west%29" in uri
        r = await c.put("/api/settings/general", json={"name": ""}, headers=h)
        assert r.json()["name"] == "microcloud-ui"
        audit = services.store.db.execute(
            "SELECT action FROM audit WHERE action = 'settings.general'"
        ).fetchall()
        assert len(audit) == 4 - 1  # the refused one isn't
    async with client(app) as c:
        h = {CSRF_HEADER: await login(c, "viewer", "viewerpw")}
        assert (await c.get("/api/settings/general")).status_code == 403
        r = await c.put("/api/settings/general", json={"name": "x"}, headers=h)
        assert r.status_code == 403


def test_every_message_says_where_from():
    n = "Home <lab> @here"
    assert kinds.slack(EV, None, n)["text"].startswith("[Home &lt;lab&gt; @⁠here]")
    assert kinds.discord(EV, None, n)["content"].startswith("\\[Home <lab\\> @here\\]")
    card = kinds.teams(EV, None, n)["attachments"][0]["content"]
    assert card["body"][0]["inlines"][0]["text"].startswith("[Home <lab> @here] 🔴")
    assert kinds.webhook(EV, None, n)["instance"] == n
    # one line first, with where it's from and how bad: a phone's preview shows that
    t = kinds.telegram_text(EV, None, n)
    assert t.startswith("<b>[Home &lt;lab&gt; @here]</b> 🔴 <b>CRITICAL: osd.2 full</b>\nd")
    assert kinds.telegram_text(EV, None).startswith("<b>[microcloud-ui]</b> 🔴 <b>CRITICAL")
    gone = [{**EV[0], "event": "resolved"}]
    again = [{**EV[0], "event": "reminder"}]
    assert kinds.telegram_text(gone, None, "Lab").startswith("<b>[Lab]</b> ✅ <b>Resolved: osd.2")
    assert kinds.telegram_text(again, None, "Lab").startswith("<b>[Lab]</b> 🔴 <b>Still CRITICAL")
    # a batch only of clearances previews as such, a mixed one by its worst
    assert kinds.telegram_text(gone * 2, None, "Lab").startswith("<b>[Lab] ✅ 2 alert changes</b>")
    warn = [{**EV[0], "alert": {**EV[0]["alert"], "severity": "warning"}}]
    assert kinds.summary(gone + warn).startswith("⚠️ 2 alert changes")
    # the name escaped in a batch's headline too
    assert kinds.telegram_text(EV * 2, None, "<a>&").startswith("<b>[&lt;a&gt;&amp;] 🔴 2 alert")
    two = kinds.telegram_text(EV * 2, None, "Lab")
    assert two.startswith("<b>[Lab] 🔴 2 alert changes, 2 critical</b>\n\n🔴 <b>CRITICAL")
    msg = mail.message(cfg(587), EV, None, "h", "Home lab")
    assert msg["Subject"] == "[Home lab] 🔴 CRITICAL: osd.2 full"
    assert msg["From"].addresses[0].display_name == "Home lab · microcloud-ui"
    plain = msg.get_body(("plain",)).get_content()
    assert "Sent by microcloud-ui (Home lab)." in plain
    assert "Home lab · microcloud-ui" in msg.get_body(("html",)).get_content()
    assert mail.message(cfg(587), EV, None, "h")["Subject"].startswith("[microcloud-ui] ")
    json.dumps(kinds.webhook(EV, None, n))


@respx.mock
async def test_sent_with_the_saved_name(svc):  # noqa: F811
    n = svc.notifier
    ch_id = channel(n)
    project_ch = channel(n, project="web", secrets={"url": SLACK})
    # by path: a project's channel connects to the address it checked
    route = respx.post(path="/services/T/B/x").mock(return_value=httpx.Response(200))
    await n.test(n.store.channel(ch_id))
    assert json.loads(route.calls.last.request.content)["text"].startswith("[microcloud-ui] ")
    svc.store.set_setting(instance.KEY, "London DC")
    await n.test(n.store.channel(ch_id))
    assert json.loads(route.calls.last.request.content)["text"].startswith("[London DC] ")
    # a project's channel, sent through its pinned client, too
    await n.test(n.store.channel(project_ch))
    assert json.loads(route.calls.last.request.content)["text"].startswith("[London DC] ")


def test_telegram_stays_within_its_limit():
    """Escaping can make text five times as long: the message still fits (D100 review)."""
    amp = {**EV[0], "alert": {**EV[0]["alert"], "title": "&" * 500, "detail": "<" * 5000}}
    for events, url in (
        ([amp] * 12, None),
        ([amp], "https://x.example/" + "&" * 500),
        ([amp], "https://x.example/" + "&" * 5000),
    ):
        out = kinds.telegram_text(events, url, "&" * 60)
        assert len(out) <= kinds.TELEGRAM_LIMIT, len(out)
        assert out.count("<b>") == out.count("</b>")
    # the last resort is the headline alone
    huge = [{**amp, "alert": {**amp["alert"], "id": i}} for i in range(10)]
    last = kinds.telegram_text(huge, "https://x.example/" + "&" * 900, "&" * 60)
    assert len(last) <= 4000 and last.endswith("\n(see the Alerts page)")
