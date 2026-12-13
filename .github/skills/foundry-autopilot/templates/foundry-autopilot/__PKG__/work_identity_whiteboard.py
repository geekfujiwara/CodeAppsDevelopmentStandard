"""Whiteboard layouts for verified work evidence and team knowledge."""

from __future__ import annotations

import io
from collections import Counter
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from .work_identity_render import MAX_PNG_BYTES, background_image, font, portrait
from .work_identity_visualization import Observation, Snapshot, VisualizationError

WIDTH, HEIGHT = 1600, 1060
INK, MUTED, PURPLE, BLUE, GREEN = "#252a32", "#525f6d", "#8664ab", "#4688b4", "#397e72"


def work_examples(references: list[Observation]) -> list[Observation]:
    return [item for item in references if item.excerpt and (item.topics or item.practices)]


def render_whiteboard(snapshot: Snapshot, mode: str, zone: str, background: bytes | None = None) -> bytes:
    image = background_image(background)
    draw = ImageDraw.Draw(image, "RGBA")
    references, person_refs, topic_refs = snapshot.citations()
    ref_by_person_topic = {
        (item.author, topic): number
        for number, item in reversed(list(enumerate(references, 1)))
        for topic in item.topics
    }
    counts = Counter(item.author for item in snapshot.observations)
    others = [(identifier, person) for identifier, person in snapshot.people.items()
              if identifier != snapshot.agent and identifier in person_refs]
    topics = snapshot.topics.most_common()

    def text(x: int, y: int, value: str, size: int = 20, color: str = INK,
             bold: bool = False, limit: int = 1400) -> None:
        face = font(size, bold)
        if draw.textlength(value, font=face) > limit:
            while value and draw.textlength(value + "…", font=face) > limit:
                value = value[:-1]
            value += "…"
        draw.text((x, y), value, font=face, fill=color)

    def panel(box: tuple[int, int, int, int], title: str, accent: str = PURPLE) -> None:
        x1, y1, x2, y2 = box
        fill = (255, 255, 255, 224) if background is not None and mode == "persona" else "#ffffff"
        draw.rounded_rectangle(box, radius=16, fill=fill, outline=INK, width=3)
        draw.line((x1 + 18, y1 + 48, min(x1 + 230, x2 - 18), y1 + 48), fill=accent, width=4)
        text(x1 + 20, y1 + 10, title, size=25, bold=True, limit=x2 - x1 - 40)

    def note(x: int, y: int, value: str, ref: str = "", *, color: str = INK, limit: int = 440) -> None:
        text(x, y, "・" + value + (f"  {ref}" if ref else ""), size=19, color=color, limit=limit)

    def small_person(x: int, y: int, identifier: str, person) -> None:
        portrait(image, person, x, y, 55)
        text(x + 70, y + 1, person.name, size=20, bold=True, limit=335)
        text(x + 70, y + 27, f"発言 {counts[identifier]}件  #{person_refs[identifier]}  {person.photo_status}",
             size=15, color=MUTED, limit=335)

    local = ZoneInfo(zone)
    period = f"{snapshot.start.astimezone(local):%Y/%m/%d} – {snapshot.end.astimezone(local):%Y/%m/%d}"
    if mode == "persona":
        panel((20, 20, 490, 420), "確認できた協業相手", PURPLE)
        if not others:
            note(40, 88, "閲覧できる会話で確認できませんでした")
        for i, (identifier, person) in enumerate(others):
            small_person(42, 84 + 57 * i, identifier, person)

        panel((1110, 20, 1580, 420), "会話に現れた仕事", BLUE)
        if not topics:
            note(1130, 88, "分類できる話題は未確認です")
        for i, (topic, count) in enumerate(topics):
            y = 90 + 61 * i
            draw.rounded_rectangle((1131, y, 1167, y + 36), radius=8, outline=PURPLE, width=2)
            text(1140, y + 4, str(i + 1), size=20, color=PURPLE, bold=True)
            text(1180, y, topic, size=23, bold=True, limit=360)
            text(1180, y + 29, f"会話 {count}件  /  根拠 #{topic_refs[topic]}", size=16, color=MUTED)

        text(535, 32, "いつもの仕事を、ひと目で", size=22, color=MUTED)
        draw.line((545, 83, 1060, 78), fill=PURPLE, width=4)
        text(530, 87, snapshot.people[snapshot.agent].name, size=52, bold=True, limit=530)
        text(532, 152, "仕事と協業のスケッチ", size=25, color=PURPLE, bold=True)
        draw.ellipse((628, 196, 972, 540), outline=PURPLE, width=5)
        draw.ellipse((619, 187, 981, 549), outline="#d9c7e8", width=2)
        portrait(image, snapshot.people[snapshot.agent], 680, 245, 240)
        panel((530, 565, 1070, 765), "本人の発言に表れた着眼点", GREEN)
        if snapshot.own_practices:
            for i, (label, item) in enumerate(snapshot.own_practices.items()):
                note(550, 628 + i * 36, label, f"#{references.index(item) + 1}", limit=480)
        else:
            note(550, 630, "該当する発言は確認できませんでした", limit=480)

        panel((20, 440, 490, 765), "一緒に話したテーマ", GREEN)
        for i, (identifier, person) in enumerate(others[:4]):
            person_topics = Counter(topic for item in snapshot.observations if item.author == identifier
                                    for topic in item.topics)
            label = " / ".join(name for name, _ in person_topics.most_common(2)) or "話題未分類"
            text(42, 505 + 58 * i, person.name, size=19, bold=True, limit=400)
            text(42, 529 + 58 * i, label, size=17, color=MUTED, limit=400)

        panel((1110, 440, 1580, 765), "本人の仕事・役割", PURPLE)
        own = Counter(topic for item in snapshot.observations if item.author == snapshot.agent
                      for topic in item.topics)
        text(1130, 503, snapshot.people[snapshot.agent].role or "AI チームメイト", size=21, bold=True, limit=410)
        if not own:
            note(1130, 545, "本人の発言からは話題を確認できませんでした")
        for i, (topic, count) in enumerate(own.most_common(5)):
            ref = ref_by_person_topic[(snapshot.agent, topic)]
            note(1130, 545 + 34 * i, f"{topic}  {count}件", f"#{ref}", limit=405)

        panel((20, 785, 1580, 1035), "仕事に関する語句を含む会話の例", BLUE)
        samples = [item for item in sorted(work_examples(references), key=lambda item: item.date, reverse=True)
                   if item.author in snapshot.people][:2]
        for i, item in enumerate(samples):
            text(43, 842 + i * 36,
                 f"#{references.index(item) + 1}  {snapshot.people[item.author].name}：「{item.excerpt}」",
                 size=19, limit=1490)
        if not samples:
            text(43, 842, "表示できる会話の抜粋はありません。", size=19, color=MUTED)
        text(43, 918, f"調査期間 {period}  /  {snapshot.reviewed_sources} チャット・{len(snapshot.observations)} 発言", size=18)
        text(43, 942, "依頼者が読めない会話・メール・予定・文書は対象外。顔や価値観は推測していません。", size=17, color=MUTED)
        gaps = " / ".join(f"{key} {count}" for key, count in sorted(snapshot.incomplete.items()))
        text(43, 967, f"取得上の制約：{gaps or '確認済みの範囲'}   /   番号はTeamsの根拠リンク", size=18, color=MUTED)
    elif mode == "team-graph":
        team_people = [(identifier, person) for identifier, person in snapshot.people.items()
                       if identifier in snapshot.team_ids and identifier in person_refs]
        _render_team(draw, image, snapshot, references, team_people, topics, person_refs,
                     ref_by_person_topic, counts, period, panel, text)
    else:
        raise ValueError(f"Unsupported whiteboard mode: {mode}")

    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    if out.tell() > MAX_PNG_BYTES:
        raise VisualizationError("image-too-large")
    return out.getvalue()


def _render_team(draw, image, snapshot, references, others, topics, person_refs,
                 edge_refs, counts, period, panel, text) -> None:
    text(32, 18, "TEAM KNOWLEDGE  /  確認できた会話から", size=18, color=BLUE, bold=True)
    text(32, 48, f"{snapshot.team_manager} さんのチーム・ナレッジグラフ", size=36, bold=True, limit=1500)
    text(33, 100, f"{period}  /  {snapshot.reviewed_sources} チャット・{len(snapshot.observations)} 発言", size=18, color=MUTED)
    panel((32, 145, 495, 882), "話したチームメンバー", BLUE)
    panel((1105, 145, 1568, 882), "会話の話題", GREEN)
    draw.rounded_rectangle((585, 166, 1015, 268), radius=22, fill="#f3ebfb", outline=PURPLE, width=3)
    text(608, 183, f"上司  {snapshot.team_manager}", size=25, bold=True, limit=380)
    text(608, 222, "直属関係：ディレクトリで確認", size=17, color=MUTED)
    team_people = others
    ys = {identifier: 252 + i * 100 for i, (identifier, _) in enumerate(team_people)}
    topic_ys = {topic: 275 + i * 116 for i, (topic, _) in enumerate(topics)}
    for identifier, _ in team_people:
        y = ys[identifier]
        if identifier != snapshot.team_manager_id:
            draw.line([(495, y + 35), (530, y + 35), (565, 240), (585, 240)], fill="#c7b3d9", width=2)
        for topic, topic_y in topic_ys.items():
            ref = edge_refs.get((identifier, topic))
            if ref is None:
                continue
            draw.line([(495, y + 35), (520, y + 35), (1068, topic_y + 29), (1105, topic_y + 29)],
                      fill="#84b4b1", width=2)
    if not team_people:
        text(53, 225, "表示できるチームメンバーは未確認", size=19, color=MUTED, limit=420)
    for identifier, person in team_people:
        y = ys[identifier]
        portrait(image, person, 53, y, 60)
        text(130, y, person.name + ("（上司）" if identifier == snapshot.team_manager_id else ""),
             size=21, bold=True, limit=340)
        text(130, y + 27, f"{counts[identifier]} 発言  #{person_refs[identifier]}  {person.photo_status}",
             size=15, color=MUTED, limit=340)
        labels = [f"{topic} #{edge_refs[(identifier, topic)]}" for topic, _ in topics
                  if (identifier, topic) in edge_refs]
        text(130, y + 48, " / ".join(labels) or "話題未分類", size=15, color=GREEN, limit=340)
        example = next((item for item in work_examples(references) if item.author == identifier), None)
        if example:
            text(130, y + 69, f"「{example.excerpt}」 #{references.index(example) + 1}",
                 size=14, color=MUTED, limit=340)
    for topic, count in topics:
        y = topic_ys[topic]
        draw.rounded_rectangle((1125, y, 1547, y + 75), radius=12, fill="#f0faf7", outline=GREEN, width=2)
        text(1144, y + 8, topic, size=22, color=GREEN, bold=True, limit=375)
        text(1144, y + 40, f"チームの発言 {count} 件", size=16, color=MUTED)
    text(560, 815, "線：本人の発言と話題", size=19, color=GREEN)
    text(560, 845, "番号：その発言の根拠", size=19, color=MUTED)
    panel((32, 902, 1568, 1032), "読み方と調査範囲", PURPLE)
    gaps = " / ".join(f"{key} {count}" for key, count in sorted(snapshot.incomplete.items()))
    text(54, 962, "直属関係は組織情報。線は閲覧可能な発言とキーワード分類の一致で、関係性や影響力は推測していません。", size=18, limit=1460)
    text(54, 992, f"取得制約：{gaps or '確認済みの範囲'}  /  番号のリンクは同じTeams会話に表示", size=17, color=MUTED, limit=1460)
