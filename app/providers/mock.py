"""Provider giả để thử giao diện/luồng dịch mà không tốn tiền API."""
from __future__ import annotations

import json
import re

from .base import LLMResult, Provider

_SRC_RE = re.compile(r"<source>\n(.*?)\n</source>", re.S)


class MockProvider(Provider):
    id = "mock"
    label = "Mock (thử nghiệm, không gọi API)"
    suggested_models = ["mock"]

    def configured(self) -> bool:
        return True

    async def complete(self, *, system, user, model, temperature, max_tokens, task="translate", images=None):
        if task=='translation_editor':
            return LLMResult(text=json.dumps({str(row['id']):{'verdict':'ok','reason':'','vi':''}
                                             for row in json.loads(user)['lines']}),input_tokens=10,output_tokens=5)
        if task=='chapter_prepare':return LLMResult(text='{"terms":[],"characters":[]}')
        if task == 'manga_ocr':
            return LLMResult(text=json.dumps([{'box_2d':[100,600,300,850],'text':'Hello!','kind':'speech','order':0,'vertical':False},{'box_2d':[400,100,600,350],'text':'Welcome.','kind':'speech','order':1,'vertical':False}]),input_tokens=20,output_tokens=10)
        if task == 'manga_proofread':   # sửa lỗi gõ mẫu; "VIẾT LẠI" giả lập model lỡ viết lại câu (phải bị chặn)
            fixes = {'BÓN TỐI': 'BÓNG TỐI', 'TỐN TẠI': 'TỒN TẠI', 'VIẾT LẠI': 'MỘT CÂU HOÀN TOÀN KHÁC HẲN NỘI DUNG'}
            out = {}
            for row in json.loads(user):
                new = row['vi']
                for bad, good in fixes.items():
                    new = new.replace(bad, good) if bad != 'VIẾT LẠI' or bad not in new else good
                if new != row['vi']:
                    out[row['id']] = new
            return LLMResult(text=json.dumps(out, ensure_ascii=False), input_tokens=10, output_tokens=5)
        if task == 'context_review':
            payload = json.loads(user)
            results = []
            for item in payload['items']:
                src,vi = item['source'],item['translation']
                row = {'paragraph':item['paragraph'],'verdict':'uncertain','reason':'Mock không kết luận nghĩa khi thiếu bằng chứng.','edits':[]}
                src_tag,vi_tag = re.search(r'\(([^()]+)\)\s*$',src),re.search(r'\(([^()]+)\)\s*$',vi)
                for term in item['terms']:
                    if src_tag and vi_tag and src_tag[1].casefold() == term['source'].casefold() and vi_tag[1] != term['target']:
                        row.update(verdict='error',error_type='speaker',reason='Nhãn người nói không khớp bản gốc.',source_quote=src_tag[0],translation_quote=vi_tag[0],
                            edits=[{'before':vi_tag[0],'after':'('+term['target']+')'}])
                        break
                    if term['source'] != term['target'] and term['source'] in vi and term['target'] not in vi and vi.count(term['source']) == 1:
                        row.update(verdict='error',error_type='wrong_term',reason='Bản giả lập còn để nguyên thuật ngữ tiếng Anh.',source_quote=term['source'],translation_quote=term['source'],
                            edits=[{'before':term['source'],'after':term['target']}])
                        break
                else:
                    if re.search(r'(?i)\b(cô ấy|anh ấy|cô|nàng|cậu ấy)\b',vi) and item['previous']:
                        row.update(verdict='ok',reason='Đại từ tiếp nối nhân vật trong ngữ cảnh trước.')
                results.append(row)
            return LLMResult(text=json.dumps(results,ensure_ascii=False))
        if task == "summary":
            return LLMResult(text="Tóm tắt giả lập: nhân vật chính gặp nhân vật mới và câu chuyện tiếp diễn.")
        if task == "graph":
            return LLMResult(
                text=json.dumps(
                    {
                        "entities": [
                            {"name_vi": "Mốc", "names_src": ["Mock"], "aliases_vi": [], "kind": "person", "description": "nhân vật chính (mẫu)"},
                            {"name_vi": "Thử", "names_src": [], "aliases_vi": ["Thử-san"], "kind": "person", "description": "bạn đồng hành (mẫu)"},
                        ],
                        "relations": [
                            {"a": "Mốc", "b": "Thử", "kind": "bạn đồng hành", "a_self": "tôi", "a_calls_b": "Thử-san",
                             "b_self": "tớ", "b_calls_a": "cậu", "note": ""}
                        ],
                    },
                    ensure_ascii=False,
                )
            )
        if task == "newterms":
            items = [{"source": "Mock", "used": "Mốc", "kind": "title",
                      "suggestions": ["Giả Lập Sư", "Mô Phỏng Giả"], "note": "chức danh mẫu"}]
            if "<known_characters>" in user:   # bộ bật danh sách nhân vật: báo thêm nhân vật có tên viết hoa trong chương
                known = user.split("</known_characters>")[0]
                for name in dict.fromkeys(re.findall(r"\[src\][^\n]*?\b([A-Z][a-z]{2,})\b", user)):
                    if name not in known and name != "Mock":
                        items.append({"source": name, "used": name, "kind": "name", "suggestions": [], "note": "",
                                      "gender": "nữ", "description": f"{name} là nhân vật mẫu.", "faction": "Vương quốc Mẫu"})
            return LLMResult(text=json.dumps(items, ensure_ascii=False))
        if task == "characters":
            ids = re.findall(r"### id=(\S+)", user)
            return LLMResult(text=json.dumps([{"id": i, "gender": "nam", "description": "Mô tả cập nhật (mẫu).", "faction": "Đế quốc Mẫu"} for i in ids], ensure_ascii=False))
        if task == "arcs":
            nums = [float(n) for n in re.findall(r"^(\d+(?:\.\d+)?) \|", user, re.M)]
            if not nums:
                return LLMResult(text="[]")
            mid = nums[len(nums) // 2]
            return LLMResult(text=json.dumps([{"name": "Arc mở đầu", "start": nums[0], "end": mid, "summary": "mẫu"},
                                              {"name": "Arc thứ hai", "start": mid, "end": nums[-1], "summary": "mẫu"}], ensure_ascii=False))
        if task == "style":
            return LLMResult(text="- Ngôi thứ nhất, người kể xưng 'tôi' (mẫu)\n- Giữ hậu tố -san (mẫu)")
        if task == "terms":
            return LLMResult(
                text=json.dumps(
                    [{"source": "Mock", "target": "Giả lập", "kind": "other", "note": "mẫu"}],
                    ensure_ascii=False,
                )
            )
        if task == "learn":
            return LLMResult(
                text=json.dumps(
                    {
                        "style": "- Giọng kể tự nhiên, hiện đại (mẫu)",
                        "address_rules": "- Nhân vật chính tự xưng 'tôi' (mẫu)",
                        "context_notes": "",
                        "extra_rules": "- Tên kỹ năng để trong [ ] (mẫu)",
                        "terms": [{"source": "Mock", "target": "Giả lập", "kind": "skill", "note": "mẫu"}],
                        "characters": [{"name_src": "Mock", "name_vi": "Mốc", "gender": "nam", "address": "tự xưng 'tôi'"}],
                    },
                    ensure_ascii=False,
                )
            )
        m = _SRC_RE.search(user)
        lines = (m.group(1) if m else "").splitlines()
        out = []
        for line in lines:
            mm = re.match(r"^\[(\d+)\]\s?(.*)$", line)
            if mm:
                out.append(f"[{mm.group(1)}] (VI) {mm.group(2)}")
        return LLMResult(text="\n".join(out))
