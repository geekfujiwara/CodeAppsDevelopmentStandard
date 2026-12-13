"""Render a Japanese whiteboard from verified facts and actual profile photos."""

from __future__ import annotations

import io
import os
from collections import Counter
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .work_identity_visualization import Mode, Person, Snapshot, VisualizationError

WIDTH, HEIGHT = 1600, 1060
INK, SECONDARY, LINE = "#172e46", "#3d556c", "#b9cddb"
BLUE, TEAL, PAPER = "#265eb0", "#086a64", "#f6fafc"
MAX_PNG_BYTES = 700_000


@lru_cache(maxsize=24)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    style = "Bold" if bold else "Regular"
    windows = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    paths = (
        Path(f"/usr/share/fonts/opentype/noto/NotoSansCJK-{style}.ttc"),
        windows / ("meiryob.ttc" if bold else "meiryo.ttc"),
    )
    for path in paths:
        if path.is_file():
            return ImageFont.truetype(str(path), size=size, index=0)
    raise VisualizationError("japanese-font-unavailable")


def portrait(canvas: Image.Image, person: Person, x: int, y: int, size: int) -> None:
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(
        (x - 4, y - 4, x + size + 3, y + size + 3), radius=8, fill="#dcecf5", outline=LINE, width=2,
    )
    if not person.photo:
        return
    with Image.open(io.BytesIO(person.photo)) as original:
        photo = ImageOps.exif_transpose(original).convert("RGBA")
    photo.thumbnail((size, size), Image.Resampling.LANCZOS)
    left = x + (size - photo.width) // 2
    top = y + (size - photo.height) // 2
    canvas.paste(photo, (left, top), photo.getchannel("A"))


def background_image(data: bytes | None) -> Image.Image:
    if data is None:
        return Image.new("RGB", (WIDTH, HEIGHT), PAPER)
    try:
        with Image.open(io.BytesIO(data)) as original:
            if original.format not in {"JPEG", "PNG", "WEBP"} or original.size != (1536, 1024):
                raise VisualizationError("image-generation-invalid")
            return (original.convert("RGB").resize((768, 509), Image.Resampling.LANCZOS)
                    .quantize(colors=32, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
                    .convert("RGB").resize((WIDTH, HEIGHT), Image.Resampling.NEAREST))
    except (OSError, ValueError) as error:
        raise VisualizationError("image-generation-invalid") from error


def render(
    snapshot: Snapshot, mode: Mode, zone: str, person_refs: dict[str, int], topic_refs: dict[str, int],
    background: bytes | None = None,
) -> bytes:
    if mode in {"persona", "team-graph"}:
        from .work_identity_whiteboard import render_whiteboard

        return render_whiteboard(snapshot, mode, zone, background)
    image = background_image(background)
    draw = ImageDraw.Draw(image)
    for x in range(24, WIDTH, 24):
        for y in range(24, HEIGHT, 24):
            draw.point((x, y), fill="#c1d5e2")

    def text(x: int, y: int, value: str, *, size: int = 22, limit: int = 1200,
             color: str = INK, bold: bool = False) -> None:
        face = font(size, bold)
        if draw.textlength(value, font=face) > limit:
            while value and draw.textlength(value + "…", font=face) > limit:
                value = value[:-1]
            value += "…"
        draw.text((x, y), value, fill=color, font=face, anchor="lt")

    def card(box: tuple[int, int, int, int], fill: str = "#ffffff") -> None:
        draw.rounded_rectangle(box, radius=22, fill=fill, outline=LINE, width=2)

    def fitted_text(x: int, y: int, value: str, *, size: int, limit: int, minimum: int = 18) -> None:
        while size > minimum and draw.textlength(value, font=font(size, True)) > limit:
            size -= 1
        text(x, y, value, size=size, limit=limit, bold=True)

    title = "仕事のナレッジグラフ" if mode == "graph" else "仕事の全体像"
    text(52, 34, "WORK IQ  /  観測スナップショット", size=20, color=BLUE, bold=True)
    text(52, 66, title, size=49, bold=True)
    local = ZoneInfo(zone)
    period = f"{snapshot.start.astimezone(local):%Y/%m/%d} — {snapshot.end.astimezone(local):%Y/%m/%d}"
    text(52, 128, f"Teams　{period}　｜　確認 {snapshot.reviewed_sources} チャット・{len(snapshot.observations)} 発言",
         size=22, color=SECONDARY)
    topics = snapshot.topics.most_common()
    others = [(key, value) for key, value in snapshot.people.items() if key != snapshot.agent]
    author_counts = Counter(item.author for item in snapshot.observations)
    person_topics = {
        key: Counter(topic for item in snapshot.observations if item.author == key for topic in item.topics)
        for key, _ in others
    }
    own_topics = Counter(
        topic for item in snapshot.observations if item.author == snapshot.agent for topic in item.topics
    )
    references, _, _ = snapshot.citations()
    topic_by_person = {
        (identifier, topic): index
        for index, item in reversed(list(enumerate(references, 1)))
        for identifier in (item.author,)
        for topic in item.topics
    }
    center = (588, 281, 1012, 630)
    person_start = max(191, (1010 - (len(others) - 1) * 105 - 93) // 2) if mode == "graph" and others else 191
    topic_start = max(191, (1010 - (len(topics) - 1) * 119 - 100) // 2) if mode == "graph" and topics else 191
    person_rows = [(52, person_start + i * 105, 486, person_start + 93 + i * 105) for i in range(len(others))]
    topic_rows = [(1114, topic_start + i * 119, 1548, topic_start + 100 + i * 119) for i in range(len(topics))]
    if mode == "graph":
        text(52, 158, "会話で観測した発言者", size=20, color=BLUE, bold=True)
        text(1114, 158, "会話で観測した話題", size=20, color=TEAL, bold=True)
        for i, box in enumerate(person_rows):
            y = (box[1] + box[3]) // 2
            anchor = 324 + i * 49
            draw.line([(box[2], y), (524, y), (554, anchor), (center[0], anchor)],
                      fill="#5c92ca", width=4, joint="curve")
        for i, box in enumerate(topic_rows):
            topic = topics[i][0]
            if not own_topics[topic]:
                continue
            y = (box[1] + box[3]) // 2
            anchor = 324 + i * 59
            draw.line([(center[2], anchor), (1050, anchor), (1076, y), (box[0], y)],
                      fill="#55a59b", width=4, joint="curve")
    else:
        text(52, 158, "01　どんな人と話している？", size=20, color=BLUE, bold=True)
        text(1114, 158, "02　どんな仕事の話をしている？", size=20, color=TEAL, bold=True)
        for x1, x2, color in ((486, 588, BLUE), (1012, 1114, TEAL)):
            y = 255 if color == BLUE else 273
            draw.line([(x1 + 6, y), (x1 + 37, y - 4), (x2 - 28, y + 37), (x2 - 8, y + 35)],
                      fill=color, width=4, joint="curve")
            draw.line([(x2 - 23, y + 24), (x2 - 8, y + 35), (x2 - 20, y + 48)], fill=color, width=3)
    for (identifier, person), box in zip(others, person_rows):
        x, y = box[:2]
        card(box)
        portrait(image, person, x + 17, y + 15, 62)
        fitted_text(x + 99, y + 12, person.name, size=24, limit=309)
        text(x + 99, y + 43, f"#{person_refs[identifier]}  ｜  {author_counts[identifier]}発言  ｜  {person.photo_status}",
             size=17, limit=309, color=SECONDARY)
        labels = " / ".join(
            f"{label} #{topic_by_person[identifier, label]}"
            for label, _ in person_topics[identifier].most_common(2)
        ) or "テーマ未確認"
        text(x + 99, y + 67, labels, size=16, limit=306, color=BLUE)
    if not others:
        card((52, 191, 486, 274))
        text(71, 220, "確認できた協業相手なし", size=22, color=SECONDARY)
    for (topic, count), box in zip(topics, topic_rows):
        x, y = box[:2]
        card(box, "#f0fcf8")
        text(x + 20, y + 16, topic, size=26, bold=True, color=TEAL)
        if mode == "graph":
            own = f"  ｜  本人 {own_topics[topic]}件" if own_topics[topic] else "  ｜  本人未確認"
            text(x + 20, y + 54, f"#{topic_refs[topic]}  ｜  全発言 {count}件{own}",
                 size=19, color=SECONDARY)
        else:
            text(x + 20, y + 54, f"#{topic_refs[topic]}  ｜  全発言 {count}件  ｜  本人 {own_topics[topic]}件",
                 size=19, color=SECONDARY)
    if not topics:
        card((1114, 191, 1548, 274))
        text(1133, 220, "定義したテーマとの一致なし", size=22, color=SECONDARY)

    card(center, "#eaf4ff")
    agent = snapshot.people[snapshot.agent]
    portrait(image, agent, 710, 305, 180)
    fitted_text(612, 496, agent.name, size=39, limit=373, minimum=22)
    text(612, 547, agent.role or "役割：AI チームメイト", size=22, limit=373)
    own_ref = f"  ｜  #{person_refs[snapshot.agent]}" if snapshot.agent in person_refs else ""
    text(612, 585, f"本人写真：{agent.photo_status}  ｜  本人発言 {author_counts[snapshot.agent]}件{own_ref}",
         size=17, limit=373, color=BLUE)

    if mode == "persona":
        card((588, 653, 1012, 815), "#fff9df")
        draw.line([(611, 693), (619, 700), (634, 683)], fill=TEAL, width=4, joint="curve")
        text(645, 673, "03　発言に表れた着眼点", size=23, bold=True)
        if snapshot.own_practices:
            for i, (label, item) in enumerate(snapshot.own_practices.items()):
                text(615, 712 + i * 29, f"・{label}　#{references.index(item) + 1}", size=19, color=SECONDARY)
        else:
            text(615, 721, "該当する本人発言は未確認", size=20, color=SECONDARY)

    card((52, 842, 1548, 1018))
    text(74, 859, "読み方と限界", size=23, bold=True)
    explanation = (
        "青線：共有チャットの発言者　｜　緑線：本人の発言に語句が一致　｜　番号：元の発言"
        if mode == "graph" else
        "相手は確認済みチャットでの発言者。組織関係や親密さを示すものではありません。"
    )
    text(74, 900, explanation, size=21)
    text(74, 933, "分類は語句に基づく目安です。価値観・影響力は未評価。メール・予定・文書・非共有チャットは対象外。", size=21)
    gaps = "／".join(f"{label} {count}" for label, count in sorted(snapshot.incomplete.items()))
    text(74, 966, f"取得制約：{gaps or '指定したTeamsの範囲内'}　｜　根拠リンクは元のTeams会話に表示",
         size=19, limit=1445, color=SECONDARY)
    output = io.BytesIO()
    image.save(output, "PNG", optimize=True)
    if output.tell() > MAX_PNG_BYTES:
        raise VisualizationError("image-too-large")
    return output.getvalue()
