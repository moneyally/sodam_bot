"""리치 메시지 받은 모양 → 보낼 모양 (util.rich_input): python tests/run_all.py rich_input

2026-12-14 꼬꼬의 소통방 예약공지 미리보기 실패 'Can't parse inputrichblock: field "photo" must be of type object':
받을 땐 사진 칸이 크기별 PhotoSize 목록인데 보낼 땐 InputMediaPhoto({"type":"photo","media":file_id}) 여야 함
(Bot API RichBlockPhoto vs InputRichBlockPhoto). 소담은 받은 blocks 를 그대로 되보내서 거절당했음."""
from fakes import FakeBot, runner

from sodam import announce, autoreply
from sodam.util import rich_input

test, run_all = runner()

PHOTO_OUT = {"type": "photo", "caption": {"text": "제휴"}, "has_spoiler": True, "photo": [
    {"file_id": "small", "file_unique_id": "a", "width": 90, "height": 90},
    {"file_id": "big", "file_unique_id": "b", "width": 1280, "height": 1280, "file_size": 99},
    {"file_id": "mid", "file_unique_id": "c", "width": 320, "height": 320}]}
TABLE = {"type": "table", "cells": [[{"text": "제휴", "is_header": True}], [{"text": "토지노"}]]}


@test
def photo_block_becomes_input_media():
    got = rich_input({"blocks": [PHOTO_OUT]})["blocks"][0]
    assert got["photo"] == {"type": "photo", "media": "big", "has_spoiler": True}, got   # 가장 큰 사진, 객체 하나
    assert got["caption"] == {"text": "제휴"} and "has_spoiler" not in got, got          # 가리기는 미디어 안으로


@test
def other_media_nested_and_list_label():
    rich = {"is_rtl": True, "blocks": [
        {"type": "collage", "blocks": [{"type": "video", "video": {"file_id": "v1", "duration": 3}},
                                        {"type": "animation", "animation": {"file_id": "g1"}}]},
        {"type": "list", "items": [{"type": "list_item", "label": "1.", "blocks": [
            {"type": "document", "document": {"file_id": "d1", "file_name": "a.pdf"}},
            {"type": "voice_note", "voice_note": {"file_id": "n1"}}]}]}]}
    got = rich_input(rich)
    col, lst = got["blocks"]
    assert col["blocks"][0]["video"] == {"type": "video", "media": "v1"}
    assert col["blocks"][1]["animation"] == {"type": "animation", "media": "g1"}
    item = lst["items"][0]
    assert "label" not in item, item                                          # 받을 때만 있는 칸
    assert item["blocks"][0]["document"] == {"type": "document", "media": "d1"}
    assert item["blocks"][1]["voice_note"] == {"type": "voice_note", "media": "n1"}
    assert got["is_rtl"] is True


@test
def table_and_already_input_blocks_unchanged():
    inp = {"type": "photo", "photo": {"type": "photo", "media": "x"}}
    assert rich_input({"blocks": [TABLE, inp]})["blocks"] == [TABLE, inp]


@test
async def announce_and_autoreply_send_input_shape():
    # 예약공지(미리보기·발송)와 자동답글 사본 둘 다 sendRichMessage 에 '보낼 모양'으로
    # 뮤테이션: announce.send_rich_message / autoreply._send_rich 에서 rich_input 빼면 실패
    bot = FakeBot()
    await announce.send_rich_message(bot, -100, {"blocks": [TABLE, PHOTO_OUT]})
    await autoreply._send_rich(bot, -100, {"blocks": [PHOTO_OUT]}, None, None)
    sent = bot.named("sendRichMessage")
    assert sent[0][1]["rich_message"]["blocks"][1]["photo"]["media"] == "big", sent[0][1]
    assert sent[0][1]["rich_message"]["blocks"][0] == TABLE
    assert sent[1][1]["rich_message"]["blocks"][0]["photo"]["media"] == "big", sent[1][1]


if __name__ == "__main__":
    run_all()
