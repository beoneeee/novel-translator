from app.chunker import chunk_items, format_numbered, parse_numbered, split_paragraphs
from app.importer import decode_bytes, split_chapters
from app.matching import match_characters, match_glossary
from app.models import Character, GlossaryEntry, SeriesConfig
from app.prompts import build_system_prompt, build_user_prompt


def test_split_paragraphs_drops_blank_and_fullwidth_space():
    assert split_paragraphs("a\r\n\r\n  b  \n　c\n") == ["a", "b", "c"]


def test_chunk_respects_limit_and_never_splits_paragraph():
    items = [(1, "a" * 40), (2, "b" * 40), (3, "c" * 40), (4, "d" * 500)]
    chunks = chunk_items(items, 100)
    assert [[i for i, _ in c] for c in chunks] == [[1, 2], [3], [4]]


def test_parse_numbered_handles_noise():
    text = "Đây là bản dịch:\n```\n[1] Xin chào\n[2] Dòng một\ntiếp dòng hai\n[3]  \n```\n"
    got = parse_numbered(text)
    assert got[1] == "Xin chào"
    assert got[2] == "Dòng một\ntiếp dòng hai"
    assert got[3] == ""
    assert 0 not in got


def test_parse_roundtrip():
    items = [(0, "Title"), (1, "x"), (2, "y")]
    assert parse_numbered(format_numbered(items)) == {0: "Title", 1: "x", 2: "y"}


def test_glossary_english_word_boundary_and_order():
    g = [
        GlossaryEntry(source="Ash", target="Tro"),
        GlossaryEntry(source="Ashford", target="Ashford"),
        GlossaryEntry(source="cat", target="mèo"),
    ]
    hits = match_glossary("Ashford met Ash. A category.", g, "en")
    assert [h.source for h in hits] == ["Ashford", "Ash"]  # "cat" không khớp trong "category"


def test_glossary_cjk_substring():
    g = [GlossaryEntry(source="灵气", target="linh khí"), GlossaryEntry(source="剑", target="kiếm")]
    hits = match_glossary("他吸收了灵气，拔出剑。", g, "zh")
    assert {h.source for h in hits} == {"灵气", "剑"}


def test_characters_match_by_alias():
    c = [Character(name_src="アリス", name_vi="Alice", aliases=["アリスちゃん"])]
    assert match_characters("アリスちゃんが笑った", c, "ja")
    assert not match_characters("ボブが笑った", c, "ja")


def test_split_chapters_multilang_headings():
    text = "第1章 开始\n甲\n乙\n第2章 继续\n丙\n"
    parts = split_chapters(text)
    assert [t for t, _ in parts] == ["第1章 开始", "第2章 继续"]
    assert parts[0][1] == ["甲", "乙"]
    assert split_chapters("Chapter 1\nfoo\nChapter 2\nbar")[1] == ("Chapter 2", ["bar"])
    assert len(split_chapters("không có tiêu đề\nchỉ một chương")) == 1


def test_decode_legacy_encodings():
    zh = "你好，世界。这是一个测试。".encode("gb18030")
    assert decode_bytes(zh, "zh") == "你好，世界。这是一个测试。"
    ja = "こんにちは、世界。".encode("cp932")
    assert decode_bytes(ja, "ja") == "こんにちは、世界。"
    assert decode_bytes("﻿abc".encode("utf-8"), "en") == "abc"


def test_system_prompt_includes_series_customisation_only_when_set():
    cfg = SeriesConfig(title="T", source_lang="zh", style_prompt="Cổ trang, trang trọng", context_notes="")
    s = build_system_prompt(cfg)
    assert "Cổ trang, trang trọng" in s
    assert "Hán Việt" in s            # gợi ý riêng cho tiếng Trung
    assert "World and story context" not in s  # mục rỗng không xuất hiện


def test_user_prompt_marks_locked_terms():
    g = [GlossaryEntry(source="灵气", target="linh khí", locked=True, note="không dịch là 'khí'")]
    u = build_user_prompt(
        [(1, "灵气")], glossary=g, characters=[], summaries=[(3, "tóm tắt")], recent=[("a", "b")]
    )
    assert "[CHUẨN khi gọi tên; không ép lặp trong từng đoạn]" in u and "linh khí" in u
    assert "Chương 3: tóm tắt" in u
    assert "<recent_translation>" in u
    assert "[1] 灵气" in u


def test_parse_numbered_drops_echoed_prompt_tags():
    text = "[1] Tôi quay đi.\n</source>\n[2] Hết chương.</source>\n[3] Anh ta hét <NTR> lên."
    assert parse_numbered(text) == {1: "Tôi quay đi.", 2: "Hết chương.", 3: "Anh ta hét <NTR> lên."}


def test_untranslated_echo_is_rejected_but_short_cries_kept():
    from app.translator import untranslated
    assert untranslated("“A neighbor of yours, then?” (Anna)", "“A neighbor  of yours, then?” (Anna)", "en")
    assert untranslated("“We will go to the harbor today.” (Johnny)", "“We will go to the harbor today.” (Johnny)", "en")
    for kept in ("“Gyaaaaaaaa!!”", "“Mia-sama, Mia-sama…” (Renato)", "“Wind Magic: [Breeze over the Valley].” (Esther)",
                 "“[Song of the Icy Hills, Lyra]” (Mirelle)", ">Nico-sama! Celina! Sara-sama!", "“Be.l.mont.-kun~?” (Aya)",
                 "*…Zun…Zun…Zun…Zun…Zun…Zun…*", "https://example.org/novel/sample/", "第２巻もあります！https://example.org/book2",
                 "— 架空の作家【第２巻】青い風 (@sample_writer) June 12, 2025"):
        assert not untranslated(kept, kept, "en"), kept
    assert untranslated("彼は明日の朝に戻ると言った。", "彼は明日の朝に戻ると言った。", "ja")
    assert not untranslated("「ノア様！」", "「ノア様！」", "ja")
    assert not untranslated("Celina-sama?", "Celina-sama?", "en")
    assert not untranslated("“A neighbor of yours, then?” (Anna)", "“Hàng xóm của anh à?” (Anna)", "en")
    assert not untranslated("Một câu tiếng Việt khá dài ở đây", "Một câu tiếng Việt khá dài ở đây", "vi")


def test_fix_speaker_tag_strips_self_correction_notes():
    from app.translator import fix_speaker_tag
    src = "“Yes…of course. See you soon.” (Celina)"
    assert fix_speaker_tag(src, "“Vâng… hẹn gặp lại nhé.” (Renato) -> (Celina)") == "“Vâng… hẹn gặp lại nhé.” (Celina)"
    assert fix_speaker_tag(src, "“Ừ… biết rồi.” (Noel / Celina)") == "“Ừ… biết rồi.” (Celina)"
    assert fix_speaker_tag("“Hey…Found it.” (Lucy)", "“Ồ… tìm ra rồi.” (Lucy) đúng là cậu đấy.” (Aya)") == "“Ồ… tìm ra rồi.” (Lucy)"
    assert fix_speaker_tag("(Sorry…) (Nico)", "(Xin lỗi…) (Renato/Nico)") == "(Xin lỗi…) (Nico)"
    # Không nhiễu → giữ nguyên, kể cả nhãn được dịch có chủ ý hoặc tên theo bảng thuật ngữ.
    for src, vi in (("“Hi.” (Celina)", "“Chào.” (Celina)"), ("“Go!” (Internet knowledge)", "“Đi!” (Kiến thức trên mạng)"),
                    ("Narration only.", "Lời kể (Renato) -> thôi")):
        assert fix_speaker_tag(src, vi) == vi
    assert fix_speaker_tag("“Hm.” (Astarot)", "“Hừm.” (Renato) -> (Astarot)", {"astarot": "Astaroth"}) == "“Hừm.” (Astaroth)"


def test_context_review_rejects_annotation_edits():
    from app.context_review import minimal_edit
    text = "“Ừ… biết rồi.” (Renato)"
    assert minimal_edit(text, [{"before": "(Renato)", "after": "(Renato) -> (Celina)"}]) is None
    assert minimal_edit(text, [{"before": "(Renato)", "after": "(Celina) [sửa lại cho đúng]"}]) is None
    assert minimal_edit(text, [{"before": "(Renato)", "after": "(Celina)"}]) == "“Ừ… biết rồi.” (Celina)"
