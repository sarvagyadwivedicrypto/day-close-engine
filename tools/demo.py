"""Walks one whole day through the real app in a browser.

    python tools/demo.py             check the walk-through and refresh the screenshots
    python tools/demo.py --video     also record the narrated video

It starts its own server on a temporary database, so it never touches real data.
Needs `pip install -e ".[demo]"`, `playwright install ffmpeg` and Chrome. Narration uses the speech
voice built into Windows.
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
import wave
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "docs" / "images"
VIDEO = ROOT / "docs" / "video" / "day-close-demo.mp4"
PORT = 8011
URL = f"http://127.0.0.1:{PORT}"
PHONE, DESK = (390, 640), (1160, 620)
FRAME = (1280, 720)


class Demo:
    def __init__(self, browser, api, video_dir):
        self.browser, self.api, self.video_dir = browser, api, video_dir
        self.tokens, self.clips = {}, []
        self.today = api.get(f"{URL}/api/config").json()["today"]

    # --- other staff, working through the API ---
    def token(self, who):
        if who not in self.tokens:
            r = self.api.post(f"{URL}/api/login", data={"person_id": who, "pin": "2468"})
            self.tokens[who] = r.json()["token"]
        return self.tokens[who]

    def post(self, who, path, body=None, status=201):
        r = self.api.post(
            f"{URL}{path}", data=body or {}, headers={"Authorization": f"Bearer {self.token(who)}"}
        )
        assert r.status == status, f"{who} {path}: {r.status} {r.text()}"

    def send(self, who, op, status=201, **payload):
        self.post(
            who,
            "/api/operations",
            {
                "idempotency_key": str(uuid.uuid4()),
                "op": op,
                "business_date": self.today,
                "payload": payload,
            },
            status,
        )

    # --- one scene is one person at one screen ---
    @contextmanager
    def scene(self, title, narration, who=None, size=DESK, path=""):
        options = {
            "viewport": {"width": size[0], "height": size[1]},
            "device_scale_factor": 1 if self.video_dir else 2,
        }
        speech, length = None, 0
        if self.video_dir:
            options |= {
                "record_video_dir": str(self.video_dir),
                "record_video_size": {"width": size[0], "height": size[1]},
            }
            speech, length = speak(narration, self.video_dir / f"{len(self.clips):02d}.wav")
        born = time.monotonic()
        context = self.browser.new_context(**options)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        if who:
            token = self.token(who)
            page.add_init_script(f"sessionStorage.setItem('token', '{token}')")
        page.goto(f"{URL}/{path}")
        expect(page.locator("main")).to_be_visible()
        page.wait_for_load_state("networkidle")
        ready = time.monotonic()
        yield page
        rest = length + 0.7 - (time.monotonic() - ready)
        if self.video_dir and rest > 0:
            page.wait_for_timeout(rest * 1000)
        shown = time.monotonic() - ready
        assert not errors, errors
        wide = page.evaluate("document.documentElement.scrollWidth > innerWidth")
        assert not wide, f"{title}: the page scrolls sideways"
        video = page.video.path() if self.video_dir else None
        context.close()
        self.clips.append((title, size, video, ready - born, shown, speech))

    def pause(self, page, seconds):
        if self.video_dir:
            page.wait_for_timeout(seconds * 1000)

    def shot(self, page, name, full=False):
        if not self.video_dir:
            if name != "offline":  # there, the message is the point
                page.evaluate("document.getElementById('toast').className = ''")
            page.wait_for_timeout(250)
            page.screenshot(path=IMAGES / f"{name}.png", full_page=full)

    def fill(self, page, name, value):
        box = page.locator(f'[name="{name}"]').first  # waiting work is listed first
        box.scroll_into_view_if_needed()
        box.fill(str(value))
        self.pause(page, 0.35)


def walk(d: Demo):
    toast = lambda page, text: expect(page.locator("#toast")).to_contain_text(text)  # noqa: E731

    with d.scene(
        "The problem",
        (
            "A dairy sends milk out in glass bottles, and the bottles have to come back. "
            "When a hundred leave and ninety six are accounted for, somebody has to answer for the "
            "other four. This is Day-Close. It checks every litre, bottle and crate, every day, and "
            "the standard is simple. Unexplained difference must be zero. Everything you will see is "
            "made-up demo data."
        ),
    ) as page:
        expect(page.get_by_text("Demo people")).to_be_visible()
        d.shot(page, "sign-in")
        d.pause(page, 14)
        page.get_by_text("Demo Founder").click()
        d.fill(page, "pin", "2468")

    with d.scene(
        "The van is loaded",
        (
            "The packing operator chooses the products and splits one pickup across two hubs. "
            "The first attempt says one hundred and one bottles, but the two hubs add up to one "
            "hundred, so the server refuses it. Once the total is corrected, the challan is recorded."
        ),
        "packer",
        path="#work",
    ) as page:
        form = page.locator('[data-op="dispatch"]')
        for name, value in {
            "t:COW-500": 101,
            "t:A2-500": 60,
            "t:COW-1L": 40,
            "EAST|p:COW-500": 45,
            "EAST|p:A2-500": 30,
            "EAST|p:COW-1L": 20,
            "EAST|c:CRATE-20": 5,
            "WEST|p:COW-500": 55,
            "WEST|p:A2-500": 30,
            "WEST|p:COW-1L": 20,
            "WEST|c:CRATE-20": 6,
        }.items():
            d.fill(page, name, value)
        form.get_by_role("button", name="Record").click()
        toast(page, "but 101 were loaded")
        d.pause(page, 3)
        d.fill(page, "t:COW-500", 100)
        form.get_by_role("button", name="Record").click()
        toast(page, "Load the van recorded")

    with d.scene(
        "No signal, no problem",
        (
            "The van driver only confirms the load. There is nothing to type. Here the phone has lost "
            "its connection, so the entry is saved on the phone. When the signal comes back it is "
            "sent. Every entry carries its own key, so a retry can never be recorded twice."
        ),
        "driver",
        PHONE,
        "#work",
    ) as page:
        expect(page.get_by_role("heading", name="Confirm load VAN-1")).to_be_visible()
        d.shot(page, "driver-confirm")
        d.pause(page, 4)
        page.context.set_offline(True)
        page.get_by_role("button", name="The load is right").click()
        expect(page.get_by_role("heading", name="Saved on this phone")).to_be_visible()
        d.shot(page, "offline")
        d.pause(page, 5)
        page.context.set_offline(False)
        page.evaluate("dispatchEvent(new Event('online'))")
        toast(page, "1 saved entry sent")

    # Someone tries an entry that is not theirs. The server refuses and journals it.
    d.send("driver", "hub_receipt", 403, trip="VAN-1", hub="EAST")

    with d.scene(
        "The hub confirms receipt",
        (
            "At East Hub the numbers are already filled in from the challan. Only forty four of the "
            "forty five bottles arrived, so the hub incharge changes that one number and confirms."
        ),
        "east",
        PHONE,
        "#work",
    ) as page:
        d.pause(page, 4)
        d.fill(page, "p:COW-500", 44)
        d.shot(page, "hub-receipt")
        d.pause(page, 1.5)
        page.get_by_role("button", name="Confirm receipt").click()
        toast(page, "Receive VAN-1 recorded")

    whole = {"returned": 10}
    d.send(
        "west",
        "hub_receipt",
        trip="VAN-1",
        hub="WEST",
        crates={"CRATE-20": 6},
        products={"COW-500": 55, "A2-500": 30, "COW-1L": 20},
    )
    for who, hub, route, person, cow in (
        ("east", "EAST", "E1", "dp1", 25),
        ("east", "EAST", "E2", "dp2", 19),
        ("west", "WEST", "W1", "dp3", 30),
        ("west", "WEST", "W2", "dp4", 25),
    ):
        d.send(
            who,
            "route_issue",
            hub=hub,
            route=route,
            person=person,
            products={"COW-500": cow, "A2-500": 15, "COW-1L": 10},
        )
        if route != "E1":
            d.send(
                who,
                "route_return",
                hub=hub,
                route=route,
                person=person,
                containers={"BOTTLE-500": {"returned": cow + 15}, "BOTTLE-1L": whole},
            )

    with d.scene(
        "Bottles come back from a route",
        (
            "Karan took out forty half-litre bottles. Thirty four came back. Three were held by "
            "customers for exchange, and a customer damaged one. That explains thirty eight. The "
            "customer is never charged. The last two bottles have no explanation, so they are charged "
            "to the delivery person, and never again to the hub."
        ),
        "east",
        PHONE,
        "#work",
    ) as page:
        d.pause(page, 4)
        for name, value in (
            ("BOTTLE-500|returned", 34),
            ("BOTTLE-500|in_exchange", 3),
            ("BOTTLE-500|customer_damaged", 1),
            ("BOTTLE-1L|returned", 10),
        ):
            d.fill(page, name, value)
            d.pause(page, 1.4)
        page.locator('[name="BOTTLE-500|broken"]').first.scroll_into_view_if_needed()
        d.shot(page, "route-return")
        page.get_by_role("button", name="Record").first.click()
        toast(page, "recorded")

    for who, hub, half, crates in (("east", "EAST", 80, 5), ("west", "WEST", 90, 6)):
        load = {"BOTTLE-500": half, "BOTTLE-1L": 20, "CRATE-20": crates}
        d.send(who, "empties_dispatch", trip="RETURN-1", hub=hub, containers=load)
        d.send("plant", "empties_receipt", trip="RETURN-1", from_hub=hub, containers=load)
    d.send("plant", "wash", container="BOTTLE-500", washed=169, broken=1)
    d.send("plant", "wash", container="BOTTLE-1L", washed=40)
    d.send("plant", "wash", container="CRATE-20", washed=11)
    d.send(
        "west",
        "hub_count",
        hub="WEST",
        containers={"BOTTLE-500": 109, "BOTTLE-1L": 50, "CRATE-20": 8},
    )

    with d.scene(
        "The closing count",
        (
            "In the evening the hub incharge counts what is really there. The app does not show the "
            "expected number until the count is recorded, so nobody can simply copy it. Then the hub "
            "can sign its day."
        ),
        "east",
        path="#work",
    ) as page:
        form = page.locator('[data-op="hub_count"]')
        for name, value in (("c:BOTTLE-500", 88), ("c:BOTTLE-1L", 50), ("c:CRATE-20", 8)):
            box = form.locator(f'[name="{name}"]')
            box.scroll_into_view_if_needed()
            box.fill(str(value))
            d.pause(page, 0.9)
        form.get_by_role("button", name="Record").click()
        toast(page, "Closing count recorded")
        d.pause(page, 1.5)
        page.get_by_role("button", name="Day board").click()
        sign = page.get_by_role("button", name="Sign East Hub")
        sign.scroll_into_view_if_needed()
        d.pause(page, 1)
        sign.click()
        toast(page, "East Hub signed")

    with d.scene(
        "One bottle has no answer",
        (
            "The Head of Distribution opens the day board. All the gates are on one page. One "
            "difference is still unexplained: the bottle that went missing between the plant and East "
            "Hub. No rule says who pays for a loss on the van, so the system does not guess. A named "
            "person has to explain it, for exactly the number that is missing."
        ),
        "head",
    ) as page:
        expect(page.get_by_text("1 difference has no explanation yet")).to_be_visible()
        d.shot(page, "board-open", full=True)
        d.pause(page, 9)
        box = page.get_by_placeholder("What happened?").first
        box.scroll_into_view_if_needed()
        d.pause(page, 2)
        box.press_sequentially(
            "Bottle broke while unloading at East Hub", delay=45 if d.video_dir else 0
        )
        page.get_by_role("button", name="Explain").first.click()
        toast(page, "Explanation recorded")

    with d.scene(
        "Everything is journaled",
        (
            "Every attempt is in the journal, including the ones that were refused. Here the driver "
            "tried to confirm a hub receipt, which is not the driver's job. Mistakes are corrected by "
            "a reversal, so the original entry always stays."
        ),
        "head",
        path="#journal",
    ) as page:
        why = page.get_by_text("Refused: Your role cannot record")
        expect(why).to_be_visible()
        d.pause(page, 2)
        why.scroll_into_view_if_needed()
        d.shot(page, "journal")

    for who, site in (("plant", "PLANT"), ("west", "WEST")):
        d.post(who, f"/api/days/{d.today}/sites/{site}/sign")

    with d.scene(
        "The founder locks the day",
        (
            "Now every site has signed and nothing is unexplained, so the founder can lock the day. "
            "The full circle check follows every bottle from the plant and back, using only the end "
            "points, and confirms the loss is fully answered for. Locking adds a seal, a fingerprint "
            "of everything that was signed. After this, no entry for the day is accepted."
        ),
        "founder",
    ) as page:
        expect(page.get_by_text("Everything recorded so far balances")).to_be_visible()
        d.pause(page, 4)
        page.locator('[data-code="G11"] summary').click()
        page.locator('[data-code="G11"]').scroll_into_view_if_needed()
        d.pause(page, 8)
        lock = page.get_by_role("button", name="Lock the day")
        lock.scroll_into_view_if_needed()
        lock.click()
        expect(page.get_by_text("Day locked. Nothing is unexplained.")).to_be_visible()
        d.shot(page, "board-locked", full=True)

    d.send("plant", "milk_draw", 409, lot="LATE", litres="5")

    with d.scene(
        "What each person answers for",
        (
            "The month page adds up each person's shortages, the deduction, and the marks taken off "
            "their score. A delivery person sees only their own row. That is Day-Close: one page, "
            "every day, that says what balanced, what did not, and who answered for it."
        ),
        "founder",
        path="#month",
    ) as page:
        expect(page.get_by_text("Karan Das")).to_be_visible()
        d.shot(page, "month")

    if not d.video_dir:
        with d.scene("", "", "head", PHONE) as page:
            d.shot(page, "board-phone")


# --- Video --------------------------------------------------------------------


def speak(text, target: Path):
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.SelectVoice('Microsoft Zira Desktop'); $s.Rate = 0;"
        "$s.SetOutputToWaveFile($env:OUT); $s.Speak($env:TEXT); $s.Dispose()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        check=True,
        env=os.environ | {"OUT": str(target), "TEXT": text},
    )
    with wave.open(str(target)) as w:
        return target, w.getnframes() / w.getframerate()


def backdrop(title, size, number, target: Path):
    from PIL import Image, ImageDraw, ImageFont

    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    bold = ImageFont.truetype(str(fonts / "segoeuib.ttf"), 30 if size == DESK else 44)
    plain = ImageFont.truetype(str(fonts / "segoeui.ttf"), 20)
    image = Image.new("RGB", FRAME, "#10312f")
    draw = ImageDraw.Draw(image)
    if size == DESK:
        draw.text((60, 24), title, font=bold, fill="#ffffff")
        draw.text(
            (FRAME[0] - 60, 32), "Day-Close, demo data", font=plain, fill="#a9c6c1", anchor="ra"
        )
    else:
        lines, line = [], ""
        for w in title.split():
            if draw.textlength(f"{line} {w}", font=bold) > 520:
                lines.append(line)
                line = ""
            line = f"{line} {w}".strip()
        draw.multiline_text(
            (90, 250), "\n".join([*lines, line]), font=bold, fill="#ffffff", spacing=10
        )
        draw.text((90, 640), "Day-Close, demo data", font=plain, fill="#a9c6c1")
    image.save(target)
    return (60, 80) if size == DESK else (760, 40)


def build_video(clips, work: Path):
    import imageio_ffmpeg

    ffmpeg, parts, jobs = imageio_ffmpeg.get_ffmpeg_exe(), [], []
    for i, (title, size, video, skip, shown, speech) in enumerate(clips):
        x, y = backdrop(title, size, i, work / f"bg{i}.png")
        part = work / f"part{i:02d}.mp4"
        parts.append(part)
        jobs.append(
            subprocess.Popen(
                [
                    ffmpeg,
                    "-y",
                    "-loglevel",
                    "error",
                    "-loop",
                    "1",
                    "-framerate",
                    "25",
                    "-i",
                    work / f"bg{i}.png",
                    "-ss",
                    f"{skip:.2f}",
                    "-i",
                    video,
                    "-i",
                    speech,
                    "-filter_complex",
                    f"[1:v]setpts=PTS-STARTPTS,fps=25[v];[0:v][v]overlay={x}:{y}:eof_action=repeat,format=yuv420p[o];"
                    "[2:a]aresample=44100,apad[a]",
                    "-map",
                    "[o]",
                    "-map",
                    "[a]",
                    "-t",
                    f"{shown:.2f}",
                    "-c:v",
                    "libx264",
                    "-crf",
                    "24",
                    "-preset",
                    "medium",
                    "-threads",
                    "2",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "96k",
                    "-ac",
                    "1",
                    part,
                ]
            )
        )
        if len(jobs) == 3:  # three at a time, so the computer stays usable
            assert not any(j.wait() for j in jobs)
            jobs = []
    assert not any(j.wait() for j in jobs)
    listing = work / "parts.txt"
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts))
    VIDEO.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            listing,
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            VIDEO,
        ],
        check=True,
    )


def captions(clips, target: Path, texts):
    def stamp(t):
        return f"{int(t // 3600):02d}:{int(t // 60 % 60):02d}:{t % 60:06.3f}"

    out, at = ["WEBVTT", ""], 0.0
    for (_, _, _, _, shown, speech), text in zip(clips, texts, strict=True):
        with wave.open(str(speech)) as w:
            length = w.getnframes() / w.getframerate()
        sentences = re.findall(r"[^.]+\.", text)
        cursor, total = at, sum(map(len, sentences))
        for s in sentences:
            end = cursor + length * len(s) / total
            out += [f"{stamp(cursor)} --> {stamp(end)}", s.strip(), ""]
            cursor = end
        at += shown
    target.write_text("\n".join(out), encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--video", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        env = os.environ | {
            "DATABASE_URL": f"sqlite:///{(work / 'demo.db').as_posix()}",
            "DEMO_MODE": "true",
        }
        server = subprocess.Popen(
            [sys.executable, "-m", "dayclose", "serve", "--demo", "--port", str(PORT)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
        )
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"{URL}/healthz", timeout=1)
                    break
                except OSError:
                    time.sleep(0.2)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="chrome" if sys.platform == "win32" else None)
                demo = Demo(browser, p.request.new_context(), work if args.video else None)
                texts = []
                if args.video:
                    original = demo.scene
                    demo.scene = lambda title, text, *a, **k: (
                        texts.append(text) or original(title, text, *a, **k)
                    )
                walk(demo)
                browser.close()
            if args.video:
                build_video(demo.clips, work)
                captions(demo.clips, VIDEO.with_suffix(".vtt"), texts)
        finally:
            server.terminate()
            server.wait()
    print("Walk-through passed.")


if __name__ == "__main__":
    main()
